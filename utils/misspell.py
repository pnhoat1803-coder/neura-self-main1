# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# Portions adapted from owo-dusk (EchoQuill, GPL-3.0).
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Human-like typo generator for stealth command simulation."""

from __future__ import annotations

import random
import string

KEYBOARD_NEIGHBORS: dict[str, list[str]] = {
    "a": ["q", "w", "s"],
    "b": ["v", "n"],
    "c": ["x", "v"],
    "d": ["s", "f"],
    "e": ["w", "r"],
    "f": ["d", "g"],
    "g": ["f", "h"],
    "h": ["g", "j"],
    "i": ["u", "o"],
    "j": ["h", "k"],
    "k": ["j", "l"],
    "l": ["k"],
    "m": ["n"],
    "n": ["b", "m"],
    "o": ["i", "p"],
    "p": ["o"],
    "q": ["w", "a"],
    "r": ["e", "t"],
    "s": ["a", "d"],
    "t": ["r", "y"],
    "u": ["y", "i"],
    "v": ["c", "b"],
    "w": ["q", "e"],
    "x": ["z", "c"],
    "y": ["t", "u"],
    "z": ["x"],
}


def swap_letter(word: str, rng: random.Random | None = None) -> str:
    r = rng or random
    if len(word) < 2:
        return word
    idx = r.randint(0, len(word) - 2)
    return word[:idx] + word[idx + 1] + word[idx] + word[idx + 2 :]


def replace_with_neighbor(word: str, rng: random.Random | None = None) -> str:
    r = rng or random
    if not word:
        return word
    candidates = [i for i, ch in enumerate(word) if ch.lower() in KEYBOARD_NEIGHBORS]
    if not candidates:
        return word
    idx = r.choice(candidates)
    new_letter = r.choice(KEYBOARD_NEIGHBORS[word[idx].lower()])
    return word[:idx] + new_letter + word[idx + 1 :]


def double_letter(word: str, rng: random.Random | None = None) -> str:
    r = rng or random
    if not word:
        return word
    parts = word.split(" ", 1)
    first_word = parts[0]
    if not first_word:
        return word
    idx = r.randint(0, len(first_word) - 1)
    first_word = first_word[:idx] + first_word[idx] + first_word[idx] + first_word[idx + 1 :]
    return first_word + (" " + parts[1] if len(parts) > 1 else "")


def one_out(word: str, rng: random.Random | None = None) -> str:
    r = rng or random
    if len(word) < 2:
        return word
    idx = r.randint(0, len(word) - 1)
    return word[:idx] + word[idx + 1 :]


def add_random_end_noise(word: str, rng: random.Random | None = None) -> str:
    r = rng or random
    return word + r.choice(string.ascii_lowercase)


def misspell_word(word: str, rng: random.Random | None = None) -> str:
    """Return a plausible typo variant of ``word``."""
    r = rng or random
    if not word:
        return word
    typo_functions = (
        (40, replace_with_neighbor),
        (20, swap_letter),
        (25, one_out),
        (10, double_letter),
        (5, add_random_end_noise),
    )
    pct = r.randint(1, 100)
    cumulative = 0
    for prob, func in typo_functions:
        cumulative += prob
        if pct <= cumulative:
            mutated = func(word, r)
            return mutated if mutated != word else replace_with_neighbor(word, r)
    return replace_with_neighbor(word, r)


def misspell_command(command: str, rng: random.Random | None = None) -> str:
    """Generate a guaranteed-different typo variant for a command string."""
    text = str(command or "")
    if not text:
        return text
    r = rng or random
    for _ in range(4):
        mutated = misspell_word(text, r)
        if mutated and mutated != text:
            return mutated
    return add_random_end_noise(text, r)
