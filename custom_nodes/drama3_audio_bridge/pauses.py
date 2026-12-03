"""Find sustained quiet stretches in the original multichannel recording."""

import numpy as np


def find_pauses(wave, rate):
    # Keep only one level per 10 ms on long recordings. Measuring power per
    # channel also works for stereo with out-of-phase dialogue.
    if rate is None or rate <= 0:
        return ()
    if wave.ndim == 1:
        wave = wave.unsqueeze(0)
    if wave.ndim != 2 or wave.shape[0] == 0 or wave.shape[-1] == 0:
        return ()
    hop = max(1, round(rate * 0.01))
    length = wave.shape[-1]
    count = (length + hop - 1) // hop
    if count == 0:
        return ()
    levels = np.empty(count, dtype=np.float32)
    for index in range(0, count, 1000):
        block = wave[:, index * hop:(index + 1000) * hop].detach().float().cpu().numpy()
        np.nan_to_num(block, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)
        power = np.square(block).mean(axis=0)
        starts = np.arange(0, power.size, hop)
        energies = np.add.reduceat(power, starts) / np.minimum(hop, power.size - starts)
        levels[index:index + len(starts)] = 10 * np.log10(np.maximum(energies, 1e-12))

    # Estimate the local noise floor and speech level over six seconds to
    # accommodate changes of room, microphone gain or background music.
    quiet = np.zeros(count, dtype=bool)
    for index in range(0, count, 100):
        nearby = levels[max(0, index - 250):index + 350]
        floor, speech = np.percentile(nearby, (15, 90))
        threshold = min(speech - 11, max(floor + 5, speech - 28))
        if speech - floor < 7 and speech < -55:
            threshold = speech + 5
        quiet[index:index + 100] = levels[index:index + 100] < threshold

    # One transient frame (for example a mouth click) can sit inside a pause.
    quiet[1:-1] |= quiet[:-2] & quiet[2:]
    changes = np.flatnonzero(np.diff(quiet.astype(np.int8), prepend=0, append=0))
    minimum = round(0.25 * rate)
    return tuple(
        (int(first) * hop / rate, min(int(last) * hop, length) / rate)
        for first, last in changes.reshape(-1, 2)
        if min(int(last) * hop, length) - int(first) * hop >= minimum
    )
