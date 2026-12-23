"""How much memory Supertonic 3 takes, as the machine sees it, for several ways of opening it."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

MODEL, READY = Path('model/onnx'), Path('ready')
NETWORKS = 'vector_estimator', 'duration_predictor', 'text_encoder', 'vocoder'
WAYS = 'in-memory', 'file', 'mapped', 'mapped no-arena', 'mapped no-arena no-packing'
FRAMES = 12, 45, 90, 220  # from one word to a long sentence


def prepare():
    import onnx
    READY.mkdir()
    for name in NETWORKS:
        onnx.save_model(onnx.load(MODEL / f'{name}.onnx'), READY / f'{name}.onnx', save_as_external_data=True, location=f'{name}.bin')
    for file in sorted([*READY.iterdir(), *(MODEL / f'{name}.onnx' for name in NETWORKS)]):
        print(f'{file.stat().st_size / 2**20:8.1f} MiB  {file}', flush=True)


def used():
    rows = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    return {name: int(rows[name].split()[0]) // 1024 for name in ('VmHWM', 'RssAnon', 'RssFile')}


def child(way):
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = 2, 1
    options.enable_cpu_mem_arena = 'no-arena' not in way
    if 'no-packing' in way:
        options.add_session_config_entry('session.disable_prepacking', '1')

    def load(name):
        if way == 'in-memory':
            import onnx
            source = onnx.load(MODEL / f'{name}.onnx').SerializeToString()
        else:
            source = (READY if 'mapped' in way else MODEL) / f'{name}.onnx'
        session = onnxruntime.InferenceSession(source, options, providers=['CPUExecutionProvider'])
        session._model_bytes = None
        return session
    flow, duration, encoder, vocoder = map(load, NETWORKS)
    print('loaded', json.dumps(used()), flush=True)
    voice = json.loads(Path('model/voice_styles/M1.json').read_text())
    style, pace = (np.array(voice[key]['data'], np.float32).reshape(voice[key]['dims']) for key in ('style_ttl', 'style_dp'))

    def say(frames):
        ids = np.arange(20, 20 + frames, dtype=np.int64)[None] % 60 + 20
        mask = np.ones((1, 1, frames), np.float32)
        duration.run(None, {'text_ids': ids, 'style_dp': pace, 'text_mask': mask})
        meaning = encoder.run(None, {'text_ids': ids, 'style_ttl': style, 'text_mask': mask})[0]
        wave = np.random.default_rng(1).standard_normal((1, 144, frames), np.float32)
        for step in range(5):
            wave = flow.run(None, {
                'noisy_latent': wave, 'text_emb': meaning, 'style_ttl': style, 'text_mask': mask, 'latent_mask': mask,
                'current_step': np.array([step], np.float32), 'total_step': np.array([5], np.float32)})[0]
        return vocoder.run(None, {'latent': wave})[0].reshape(-1)
    say(FRAMES[0])
    took, waves = [], []
    for frames in FRAMES:
        start = time.monotonic()
        waves.append(say(frames))
        took.append(round(time.monotonic() - start, 2))
    for _ in range(4):
        pair = [threading.Thread(target=say, args=(frames,)) for frames in FRAMES[2:]]
        for one in pair:
            one.start()
        for one in pair:
            one.join()
    print('after', json.dumps(used()), 'seconds', took, flush=True)
    np.save(way.replace(' ', '-'), np.concatenate(waves))
    time.sleep(1)


def available():
    with open('/proc/meminfo') as file:
        return next(int(line.split()[1]) for line in file if line.startswith('MemAvailable:')) / 1024


def main():
    subprocess.run([sys.executable, __file__, 'prepare'], check=True)
    for way in WAYS:
        time.sleep(3)
        before = least = available()
        run = subprocess.Popen([sys.executable, __file__, way], stdout=subprocess.PIPE, text=True)
        lines, last, most = [], [], 0
        reader = threading.Thread(target=lambda: lines.extend(run.stdout))
        reader.start()
        while run.poll() is None:
            now = available()
            least, last = min(least, now), [*last[-40:], now]
            try:
                text = Path(f'/proc/{run.pid}/status').read_text()
                most = max(most, next(int(line.split()[1]) for line in text.splitlines() if line.startswith('RssAnon')) // 1024)
            except (OSError, StopIteration):
                pass
            time.sleep(.01)
        reader.join()
        print(f'== {way}: {before - least:.0f} MiB less available at most, {before - sorted(last)[len(last) // 2]:.0f} at the end, '
              f'{most} anonymous at most')
        print(''.join('   ' + line for line in lines), end='')
        mine, first = np.load(way.replace(' ', '-') + '.npy'), np.load('in-memory.npy')
        print('   biggest difference with the first:', mine.shape == first.shape and float(np.abs(mine - first).max()), flush=True)


if __name__ == '__main__':
    main() if len(sys.argv) == 1 else prepare() if sys.argv[1] == 'prepare' else child(sys.argv[1])
