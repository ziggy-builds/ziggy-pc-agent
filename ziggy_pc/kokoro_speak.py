"""Speak one line with Kokoro-82M (af_nova). Run by the voice venv.

Usage: python kokoro_speak.py <model.onnx> <voices.bin> <out.wav>
Text arrives on stdin.
"""
import sys

import soundfile as sf
from kokoro_onnx import Kokoro

model, voices, out = sys.argv[1], sys.argv[2], sys.argv[3]
text = sys.stdin.read().strip()[:400]
kokoro = Kokoro(model, voices)
samples, rate = kokoro.create(text, voice="af_nova", speed=1.0,
                              lang="en-us")
sf.write(out, samples, rate)
