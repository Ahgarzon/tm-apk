"""The microphone and the loudspeaker of the emulator, through its own gRPC door.

The phone hears a quiet room all the time, and a recording when its path arrives by the standard input.
What the phone plays goes to the file of the first argument: 16000 samples per second, one channel, 16 bits.
It runs apart from the driver, with the pinned packages of android_matrix_sound.txt and without any secret.
"""
import array
import queue
import random
import sys
import threading
import time
import wave

RATE, STEP = 16000, 1600  # a tenth of a second
CALL = '/android.emulation.control.EmulatorController/'


# ---- Two small messages, written by hand: they do not deserve a protobuf compiler ----

def number(value):
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes([*out, value])


def field(position, data):
    if isinstance(data, int):
        return number(position << 3) + number(data)
    return number(position << 3 | 2) + number(len(data)) + data


FORMAT = field(1, RATE) + field(3, 1)  # 16 bits; one channel is what it understands without saying it


def samples(packet):
    """The sound of a packet, which is its third field."""
    at = 0

    def read():
        nonlocal at
        value = shift = 0
        while True:
            byte = packet[at]
            at += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value
    while at < len(packet):
        key = read()
        size = read()
        if key & 7 == 2:
            if key >> 3 == 3:
                return packet[at:at+size]
            at += size
    return b''


# ---- The room ----

def room(orders):
    """A quiet room as a microphone hears it, second by second, and what somebody says in it."""
    quiet = array.array('h', (random.randint(-9, 9) for _ in range(STEP))).tobytes()
    due = time.monotonic()
    while True:
        try:
            with wave.open(orders.get_nowait()) as file:
                said = file.readframes(file.getnframes())
        except queue.Empty:
            said = quiet
        for start in range(0, len(said), len(quiet)):
            time.sleep(max(0, due-time.monotonic()))
            due = max(due, time.monotonic()-.2)+STEP/RATE
            yield field(1, FORMAT) + field(3, said[start:start+len(quiet)])


def main(speaker):
    import grpc
    orders, channel = queue.Queue(), grpc.insecure_channel('127.0.0.1:8554')
    grpc.channel_ready_future(channel).result(timeout=60)

    def listen():
        with open(speaker, 'ab') as file:
            for packet in channel.unary_stream(CALL+'streamAudio')(FORMAT):
                file.write(samples(packet))
                file.flush()
    threading.Thread(target=listen, daemon=True).start()
    threading.Thread(target=lambda: channel.stream_unary(CALL+'injectAudio')(room(orders)), daemon=True).start()
    for line in sys.stdin:
        orders.put(line.strip())


if __name__ == '__main__':
    main(sys.argv[1])
