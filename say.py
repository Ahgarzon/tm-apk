"""Says each phrase of phrases.json with Supertonic 3 (voice M1) and keeps the raw voice.

    python say.py MODEL_FOLDER OUTPUT.npz
"""
import json
import sys
import unicodedata
from pathlib import Path

import numpy as np
import onnxruntime

RATE, BLOCK, STEPS, SPEED = 44100, 3072, 8, 1.08
folder = Path(sys.argv[1])
encoder, duration, flow, vocoder = (
    onnxruntime.InferenceSession(folder / f'onnx/{name}.onnx', providers=['CPUExecutionProvider'])
    for name in ('text_encoder', 'duration_predictor', 'vector_estimator', 'vocoder'))
letters = json.loads((folder / 'onnx/unicode_indexer.json').read_text())
voice = json.loads((folder / 'voice_styles/M1.json').read_text())
style, pace = (np.array(voice[key]['data'], np.float32).reshape(voice[key]['dims']) for key in ('style_ttl', 'style_dp'))

said = {}
for number, (language, words) in enumerate(json.loads(Path('phrases.json').read_text(encoding='utf-8'))):
    text = unicodedata.normalize('NFKD', words)
    text = ''.join(c for c in text if ord(c) < len(letters) and letters[ord(c)] >= 0)
    text = f'<{language}>{text}</{language}>'
    ids = np.array([[letters[ord(c)] for c in text]], np.int64)
    mask = np.ones((1, 1, ids.shape[1]), np.float32)
    length = duration.run(None, {'text_ids': ids, 'style_dp': pace, 'text_mask': mask})[0][0] / SPEED
    size = int(length * RATE)
    meaning = encoder.run(None, {'text_ids': ids, 'style_ttl': style, 'text_mask': mask})[0]
    frames = -(-size // BLOCK)
    wave = np.random.default_rng(1).standard_normal((1, 144, frames), np.float32)
    for step in range(STEPS):
        wave = flow.run(None, {
            'noisy_latent': wave, 'text_emb': meaning, 'style_ttl': style, 'text_mask': mask,
            'latent_mask': np.ones((1, 1, frames), np.float32),
            'current_step': np.array([step], np.float32), 'total_step': np.array([STEPS], np.float32)})[0]
    said[str(number)] = vocoder.run(None, {'latent': wave})[0].reshape(-1)[:size]
    print(number, language, len(words), f'{size / RATE:.2f} s', flush=True)
np.savez_compressed(sys.argv[2], **said)
