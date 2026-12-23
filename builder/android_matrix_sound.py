"""The microphone and the loudspeaker of the emulator, through its own gRPC door.

Every line of the standard input is the path of a recording, which is said into the microphone. The answer, a line of
the standard output, is how many seconds the phone took to hear it, or an error when nothing in it was listening.
What the phone plays goes to the file of the first argument: 16000 samples per second, one channel, 16 bits.
It runs apart from the driver, with the pinned packages of android_matrix_sound.txt and without any secret.
"""
import sys
import threading
import time
import wave

RATE, STEP = 16000, 3200  # bytes in a tenth of a second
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


def speech(recording):
    """A recording in short pieces, with half a second of silence before it and a whole one after."""
    with wave.open(recording) as file:
        said = bytes(RATE) + file.readframes(file.getnframes()) + bytes(2*RATE)
    for start in range(0, len(said), STEP):
        yield field(1, FORMAT) + field(3, said[start:start+STEP])


def main(speaker):
    import grpc
    channel = grpc.insecure_channel('127.0.0.1:8554')
    grpc.channel_ready_future(channel).result(timeout=60)

    def listen():
        with open(speaker, 'ab') as file:
            for packet in channel.unary_stream(CALL+'streamAudio')(FORMAT):
                file.write(samples(packet))
                file.flush()
    threading.Thread(target=listen, daemon=True).start()
    for line in sys.stdin:
        begun = time.monotonic()
        try:
            channel.stream_unary(CALL+'injectAudio')(speech(line.strip()), timeout=20)
            print(round(time.monotonic()-begun, 1), flush=True)
        except grpc.RpcError as error:
            print(error.code().name, flush=True)


if __name__ == '__main__':
    main(sys.argv[1])
