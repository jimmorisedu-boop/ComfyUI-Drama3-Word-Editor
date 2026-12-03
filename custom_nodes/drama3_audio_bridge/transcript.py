"""Local GigaAM transcription, word alignment and targeted edits."""
import json
import hashlib
import re
from bisect import bisect_left, bisect_right
from functools import lru_cache
from math import isfinite
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory

import folder_paths
import soundfile
import torch
from comfy_api.latest import io
from comfy_execution.graph_utils import ExecutionBlocker

from .timeline import build_timeline, normalise_timeline


WordTimes = io.Custom("DRAMA3_ASR_WORD_TIMES")
WordEditPlan = io.Custom("DRAMA3_WORD_EDIT_PLAN")
WORD_MARGIN_SECONDS = 0.10
# Context is deliberately conservative.  A word separated from the target by
# a longer pause is a new phrase, not conditioning context for the edit.
CONTEXT_WORD_MAX_GAP_SECONDS = 0.25
MODE_AUTO = "Авто"
MODE_TRANSCRIBE = "Расшифровать"
MODE_FIND = "Найти вхождения"
MODE_REPLACE = "Заменить"
EDIT_SCOPE_WORD_CONTEXT = "Word context"
EDIT_SCOPE_PAUSE = "Pause to pause"

# Pause plans are deliberately bounded.  A long-form transcript must never
# turn a missing/ambiguous quiet interval into an unbounded whole-recording
# FIM prompt.  The limits are generous for a sentence while keeping the
# source voice context local and recoverable.
PAUSE_MAX_SEGMENT_SECONDS = 20.0
PAUSE_MAX_SEGMENT_WORDS = 48
PAUSE_MATCH_TOLERANCE_SECONDS = 0.22


def _phrase_key(scope, source_text, start, end):
    """Return an opaque, deterministic identity for one editable segment.

    Phrase overrides are sent back by the browser on a later queue run.  The
    identity therefore must not contain an occurrence number (numbers change
    when a Find row is edited), and must not contain the replacement text (the
    user is free to change that text).  Source spelling, edit scope and the
    actual acoustic interval are enough to distinguish two adjacent repeats.
    """
    try:
        start_value = float(start)
        end_value = float(end)
    except (TypeError, ValueError):
        start_value = end_value = 0.0
    payload = {
        "scope": str(scope or EDIT_SCOPE_WORD_CONTEXT),
        "source": str(source_text or ""),
        "start": round(start_value, 6),
        "end": round(end_value, 6),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    # Keep the value deliberately opaque.  The prefix is useful when looking
    # at a serialized graph, while the digest prevents users from depending
    # on internal timing/text formatting.
    return "phrase_" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:24]


def _spoken_phrase(text):
    """Normalize a literal phrase for bridge ASR evidence checks."""
    return " ".join(_spoken_parts(text)).strip()


def _phrase_pattern(phrase):
    # Russian ASR can add ё in the formatted text while raw tokens spell it е.
    spelling = re.sub("[её]", "[её]", re.escape(phrase), flags=re.IGNORECASE)
    return re.compile(rf"(?<!\w){spelling}(?!\w)", re.IGNORECASE)


@lru_cache(maxsize=1)
def _load_gigaam(model_dir: Path):
    from transformers import AutoModel

    if not (model_dir / "model.safetensors").is_file():
        raise FileNotFoundError(f"GigaAM-v4 weights are missing from {model_dir}")
    return AutoModel.from_pretrained(
        str(model_dir), local_files_only=True, trust_remote_code=True, device="cpu"
    ).eval()


def _gigaam_model_dir() -> Path:
    """Resolve the pinned GigaAM snapshot in ComfyUI's ASR search paths."""
    primary = Path(folder_paths.models_dir) / "asr"
    try:
        extras = folder_paths.get_folder_paths("asr")
    except KeyError:
        extras = ()
    roots = list(dict.fromkeys([primary, *map(Path, extras)]))
    names = ("GigaAM-v4-rnnt", "GigaAM-v4")
    named = [root / name for root in roots for name in names]
    for candidate in (*named, *roots):
        if all((candidate / file).is_file() for file in (
            "model.safetensors", "config.json", "modeling_gigaam.py",
            "raw_tokenizer.model", "e2e_tokenizer.model", "vad.safetensors", "vad_config.json",
        )):
            return candidate
    raise FileNotFoundError(
        f"Complete GigaAM-v4 snapshot required in {primary / names[0]} "
        "or a configured ComfyUI asr model directory."
    )


def _match_words(pattern, words):
    """Return ``(first, last)`` word indices for each transcript match.

    GigaAM's word timestamps are a list of small objects rather than plain
    dictionaries.  Keep this helper deliberately linear in the word count so
    it remains cheap for long-form clips while retaining the old occurrence
    ordering contract.
    """
    ends = []
    offset = 0
    for word in words:
        text = _word_text(word)
        end = offset + len(text)
        ends.append(end)
        offset = end + 1
    joined = " ".join(_word_text(word) for word in words)
    matches = []
    for match in pattern.finditer(joined):
        first = bisect_right(ends, match.start())
        last = bisect_left(ends, match.end())
        if first > last or first >= len(words):
            continue
        matches.append((first, last))
    return matches


def _word_text(word):
    """Read a word's spelling from a GigaAM object or a legacy dict."""
    if isinstance(word, Mapping):
        value = word.get("text", "")
    else:
        value = getattr(word, "text", "")
    return "" if value is None else str(value)


def _word_sequences(word_times):
    """Yield usable raw/e2e word lists from a legacy or current payload."""
    if not isinstance(word_times, dict):
        return
    seen = set()
    for head in ("raw", "e2e"):
        words = word_times.get(head)
        if words is None:
            continue
        words = tuple(words)
        marker = id(words)
        if not words or marker in seen:
            continue
        seen.add(marker)
        yield head, words


def _word_seconds(word, attribute):
    try:
        value = float(word.get(attribute) if isinstance(word, Mapping) else getattr(word, attribute))
    except (AttributeError, TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def _alignment_data(pattern, word_times, count):
    """Return the word head, matches, cores and narrow spans for ``pattern``.

    Keeping the selected word head alongside the spans is important for
    contextual planning: the optional context tuple must use the same GigaAM
    alignment that produced the narrow splice interval.  The public helper
    below still returns only the old span tuple.
    """
    duration = None
    if isinstance(word_times, dict):
        try:
            duration = float(word_times.get("duration"))
        except (TypeError, ValueError):
            duration = None
    if duration is None or not isfinite(duration) or duration <= 0:
        raise ValueError("GigaAM word timestamps are missing a valid audio duration")

    for head, words in _word_sequences(word_times):
        matched = _match_words(pattern, words)
        if len(matched) != count:
            continue

        cores = []
        valid = True
        for first, last in matched:
            start = _word_seconds(words[first], "start")
            end = _word_seconds(words[last], "end")
            if start is None or end is None or not (0 <= start < end <= duration):
                valid = False
                break
            # Reject overlapping acoustic cores: there is no unambiguous place
            # to put a splice boundary in this case.
            if cores and start < cores[-1][1]:
                valid = False
                break
            cores.append((start, end, first, last))
        if not valid:
            continue

        spans = []
        for start, end, first, last in cores:
            left = max(0.0, start - WORD_MARGIN_SECONDS)
            right = min(duration, end + WORD_MARGIN_SECONDS)
            if first:
                previous_end = _word_seconds(words[first - 1], "end")
                if previous_end is not None and previous_end <= start:
                    # Only clip when the normal margin reaches the preceding
                    # core.  For ordinary gaps this leaves the old timings
                    # untouched (e.g. 10.586–11.106 in the demo clip).
                    boundary = (previous_end + start) / 2.0
                    if left < boundary:
                        left = boundary
            if last + 1 < len(words):
                next_start = _word_seconds(words[last + 1], "start")
                if next_start is not None and end <= next_start:
                    boundary = (end + next_start) / 2.0
                    if right > boundary:
                        right = boundary
            if not (isfinite(left) and isfinite(right) and 0 <= left < right <= duration):
                valid = False
                break
            spans.append((left, right))
        if not valid:
            continue

        # The midpoint clipping above normally guarantees this.  Keep an
        # explicit check so a malformed ASR result produces a useful error
        # instead of overlapping bridge jobs.
        if any(spans[i][1] > spans[i + 1][0]
               for i in range(len(spans) - 1)):
            continue
        return {
            "duration": duration,
            "pause_spans": tuple(word_times.get("pause_spans") or ()) if isinstance(word_times, dict) else (),
            "head": head,
            "words": words,
            "matches": matched,
            "cores": tuple(cores),
            "spans": tuple(spans),
        }
    raise ValueError("GigaAM could not unambiguously align all occurrences with the audio")


def _find_edit_spans(pattern, word_times, count):
    """Align every transcript occurrence to a safe acoustic edit window.

    The returned spans are in transcript occurrence order.  The normal 100 ms
    margin is preserved for isolated words (important for the original short
    demo); if another acoustic word would fall inside that margin, the window
    is clipped at the midpoint between the two word cores.  This keeps nearby
    selected edits disjoint and protects unselected repeats.
    """
    return _alignment_data(pattern, word_times, count)["spans"]


def _find_edit_span(pattern, word_times, index, count):
    spans = _find_edit_spans(pattern, word_times, count)
    try:
        return spans[index]
    except (IndexError, TypeError):
        raise ValueError("GigaAM could not align this occurrence with the audio") from None


def _default_occurrence_index(occurrence, count):
    choice = str(occurrence or "last").strip().casefold()
    if choice not in {"first", "last"}:
        raise ValueError("occurrence must be 'first' or 'last'")
    return 0 if choice == "first" else count - 1


def _parse_selection(selection, count, occurrence):
    """Resolve the optional selection widget to sorted zero-based indices."""
    text = str(selection or "").strip()
    default = _default_occurrence_index(occurrence, count)
    if not text:
        return (default,), False
    lowered = text.casefold()
    if lowered in {"preview", "список"}:
        return (default,), True
    if lowered in {"all", "все"}:
        return tuple(range(count)), False

    if not re.fullmatch(r"\s*\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)*\s*", text):
        raise ValueError(
            "Match numbers must be a number, comma-separated numbers or ranges, or all."
        )
    selected = set()
    for token in text.split(","):
        token = token.strip()
        if "-" in token:
            first_text, last_text = re.split(r"\s*-\s*", token, maxsplit=1)
            first, last = int(first_text), int(last_text)
            if first > last:
                raise ValueError(f"Match range {first}-{last} is backwards.")
            values = range(first, last + 1)
        else:
            values = (int(token),)
        for value in values:
            if value < 1 or value > count:
                if count == 1:
                    raise ValueError("One match found. Enter 1 or leave Match numbers blank.")
                raise ValueError(f"Match number {value} is out of range. Enter a number from 1 to {count}.")
            selected.add(value - 1)
    if not selected:
        raise ValueError("selection did not name an occurrence")
    return tuple(sorted(selected)), False


def _token_spans(transcript):
    return tuple(re.finditer(r"\S+", transcript))


def _surrounding_text(transcript, match, radius=3, tokens=None):
    tokens = _token_spans(transcript) if tokens is None else tokens
    if not tokens:
        return match.group()
    target = bisect_right([token.end() for token in tokens], match.start())
    target = min(target, len(tokens) - 1)
    first = max(0, target - radius)
    last = min(len(tokens), target + radius + 1)
    return " ".join(token.group() for token in tokens[first:last])


def _is_long_transcript(transcript, word_times):
    """Use local prompts for long-form audio, while preserving short behavior."""
    try:
        duration = float(word_times.get("duration"))
    except (AttributeError, TypeError, ValueError):
        duration = 0.0
    # GigaAM switches to transcribe_longform above 30 s.  The word-count
    # fallback also handles synthetic/legacy payloads that omit duration.
    return duration > 30.0 or len(re.findall(r"\S+", transcript)) > 120


def _local_target_transcript(transcript, matches, index, replacement_word, long_form, tokens=None):
    """Build one bridge prompt, bounded for long clips and full for short ones."""
    match = matches[index]
    if not long_form:
        return transcript[:match.start()] + replacement_word + transcript[match.end():]
    tokens = _token_spans(transcript) if tokens is None else tokens
    if not tokens:
        return replacement_word
    token_ends = [token.end() for token in tokens]
    token_starts = [token.start() for token in tokens]
    target = min(bisect_right(token_ends, match.start()), len(tokens) - 1)
    match_last = max(target, bisect_left(token_starts, match.end()) - 1)
    # Keep enough acoustic/text context for FIM to sound natural without
    # handing every selected edit the entire long recording transcript.
    first_token = max(0, target - 10)
    last_token = min(len(tokens), match_last + 11)
    start = tokens[first_token].start()
    end = tokens[last_token - 1].end()
    local = transcript[start:end]
    local_match_start = match.start() - start
    local_match_end = match.end() - start
    return local[:local_match_start] + replacement_word + local[local_match_end:]


_CONTEXT_BOUNDARY_PUNCTUATION = re.compile(r"[^\w\s'’\-]", re.UNICODE)


def _spoken_parts(text):
    """Return punctuation-free spoken words for an ASR trim phrase."""
    return tuple(re.findall(r"[\w]+(?:['’\-][\w]+)*", str(text), flags=re.UNICODE))


def _spoken_key(text):
    """Normalize one word/token for a conservative ASR/text comparison."""
    return tuple(part.casefold().replace("ё", "е") for part in _spoken_parts(text))


def _match_token_bounds(match, tokens):
    """Return transcript token indices covered by a regex match."""
    if not tokens:
        return None
    starts = [token.start() for token in tokens]
    ends = [token.end() for token in tokens]
    first = bisect_right(ends, match.start())
    if first >= len(tokens) or tokens[first].start() >= match.end():
        return None
    last = first
    while last + 1 < len(tokens) and tokens[last + 1].start() < match.end():
        last += 1
    # ``starts`` is intentionally used to keep this helper robust to a match
    # beginning at a token boundary after unusual whitespace.
    if starts[first] >= match.end() or ends[last] <= match.start():
        return None
    return first, last


def _has_boundary_punctuation(text, side):
    value = str(text or "").strip()
    if not value:
        return False
    character = value[0] if side == "left" else value[-1]
    return bool(_CONTEXT_BOUNDARY_PUNCTUATION.fullmatch(character))


def _context_boundary_is_clean(transcript, tokens, target_first, target_last, candidate, side):
    """Reject phrase expansion across punctuation or a sentence boundary."""
    candidate_text = tokens[candidate].group()
    if side == "left":
        target_text = tokens[target_first].group()
        between = transcript[tokens[candidate].end():tokens[target_first].start()]
        return (
            not _has_boundary_punctuation(candidate_text, "right")
            and not _has_boundary_punctuation(target_text, "left")
            and not _CONTEXT_BOUNDARY_PUNCTUATION.search(between)
        )
    target_text = tokens[target_last].group()
    between = transcript[tokens[target_last].end():tokens[candidate].start()]
    return (
        not _has_boundary_punctuation(target_text, "right")
        and not _has_boundary_punctuation(candidate_text, "left")
        and not _CONTEXT_BOUNDARY_PUNCTUATION.search(between)
    )


def _intervals_overlap(first_start, first_end, second_start, second_end):
    return first_start < second_end and second_start < first_end


def _context_candidate(words, index, duration, target_start, target_end):
    """Return a finite acoustic core for one adjacent word, or ``None``."""
    if index < 0 or index >= len(words):
        return None
    text = _word_text(words[index])
    if not _spoken_parts(text):
        return None
    start = _word_seconds(words[index], "start")
    end = _word_seconds(words[index], "end")
    if start is None or end is None or not (0 <= start < end <= duration):
        return None
    if start < target_end and end > target_start:
        return None
    gap = target_start - end if end <= target_start else start - target_end
    if not isfinite(gap) or gap < 0 or gap > CONTEXT_WORD_MAX_GAP_SECONDS:
        return None
    return (start, end, index)


def _contextual_edit_plans(transcript, specs, reserved_matches=None):
    """Add safe optional context tuples to narrow edit specifications.

    Each spec must contain ``match``, ``span``, ``local_text``,
    ``replacement``, ``alignment`` and ``match_index``.  The returned entries
    keep the narrow four-item contract and append a nested fifth tuple only
    when one or two adjacent words can be included without claiming another
    edit's source samples.  A conservative narrow-only fallback is used for
    any ambiguity.
    """
    if not specs:
        return []
    tokens = _token_spans(transcript)
    if not tokens:
        return [
            (float(spec["span"][0]), float(spec["span"][1]), spec["local_text"], spec["replacement"])
            for spec in specs
        ]
    reserved_matches = tuple(reserved_matches or ())
    selected_cores = []
    narrow_spans = []
    duration = None
    for spec_index, spec in enumerate(specs):
        alignment = spec.get("alignment") or {}
        duration = alignment.get("duration", duration)
        match_index = spec["match_index"]
        try:
            core = alignment["cores"][match_index]
        except (KeyError, IndexError, TypeError):
            core = None
        if core is not None:
            selected_cores.append((float(core[0]), float(core[1]), spec_index))
        narrow_spans.append((float(spec["span"][0]), float(spec["span"][1])))
    if duration is None or not isfinite(float(duration)) or duration <= 0:
        return [
            (float(spec["span"][0]), float(spec["span"][1]), spec["local_text"], spec["replacement"])
            for spec in specs
        ]
    duration = float(duration)

    candidates = []
    for spec_index, spec in enumerate(specs):
        alignment = spec.get("alignment") or {}
        match = spec["match"]
        try:
            first, last = alignment["matches"][spec["match_index"]]
            words = alignment["words"]
            target_start, target_end = (
                float(alignment["cores"][spec["match_index"]][0]),
                float(alignment["cores"][spec["match_index"]][1]),
            )
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        token_bounds = _match_token_bounds(match, tokens)
        if token_bounds is None:
            continue
        token_first, token_last = token_bounds
        for side, candidate_word_index, candidate_token_index in (
            ("left", first - 1, token_first - 1),
            ("right", last + 1, token_last + 1),
        ):
            if candidate_token_index < 0 or candidate_token_index >= len(tokens):
                continue
            candidate = _context_candidate(words, candidate_word_index, duration, target_start, target_end)
            if candidate is None:
                continue
            candidate_start, candidate_end, _ = candidate
            candidate_span = (tokens[candidate_token_index].start(), tokens[candidate_token_index].end())
            # Raw GigaAM occasionally drops/reorders a token.  The acoustic
            # index is still useful for timing, but it must agree with the
            # formatted transcript neighbor before we expose context metadata.
            if _spoken_key(_word_text(words[candidate_word_index])) != _spoken_key(
                tokens[candidate_token_index].group()
            ):
                continue
            current_span = match.span()
            if any(
                candidate_span[0] < reserved_end
                and reserved_start < candidate_span[1]
                and (reserved_start, reserved_end) != current_span
                for reserved_start, reserved_end in reserved_matches
            ):
                continue
            if not _context_boundary_is_clean(
                transcript,
                tokens,
                token_first,
                token_last,
                candidate_token_index,
                side,
            ):
                continue
            # A context word is not allowed to consume the acoustic core of a
            # different selected edit, even when transcript spellings differ.
            if any(
                other_index != spec_index
                and _intervals_overlap(candidate_start, candidate_end, other_start, other_end)
                for other_start, other_end, other_index in selected_cores
            ):
                continue
            candidates.append(
                {
                    "spec_index": spec_index,
                    "side": side,
                    "word_index": candidate_word_index,
                    "token_index": candidate_token_index,
                    "start": candidate_start,
                    "end": candidate_end,
                    "token_first": token_first,
                    "token_last": token_last,
                    "target_start": target_start,
                    "target_end": target_end,
                    "blocked": False,
                }
            )

    # Two selected edits must never claim the same adjacent word (or
    # overlapping malformed timing cores).  Dropping both sides is the safe
    # deterministic fallback; narrow plans remain fully usable.
    seen_tokens = {}
    for candidate in candidates:
        previous = seen_tokens.get(candidate["token_index"])
        if previous is not None and previous["spec_index"] != candidate["spec_index"]:
            previous["blocked"] = True
            candidate["blocked"] = True
        elif previous is None:
            seen_tokens[candidate["token_index"]] = candidate
    active = []
    for candidate in sorted(candidates, key=lambda item: (item["start"], item["end"])):
        active = [
            other for other in active
            if other["end"] > candidate["start"]
        ]
        for other in active:
            if other["spec_index"] == candidate["spec_index"]:
                continue
            other["blocked"] = True
            candidate["blocked"] = True
        active.append(candidate)

    proposed = {}
    for spec_index, spec in enumerate(specs):
        own = [
            candidate
            for candidate in candidates
            if candidate["spec_index"] == spec_index and not candidate["blocked"]
        ]
        if not own:
            continue
        expanded_start, expanded_end = narrow_spans[spec_index]
        left = next((candidate for candidate in own if candidate["side"] == "left"), None)
        right = next((candidate for candidate in own if candidate["side"] == "right"), None)
        if left is not None:
            expanded_start = max(0.0, left["start"] - WORD_MARGIN_SECONDS)
            if left["word_index"] > 0:
                previous_word = specs[spec_index]["alignment"]["words"][left["word_index"] - 1]
                previous_start = _word_seconds(previous_word, "start")
                previous_end = _word_seconds(previous_word, "end")
                if (
                    previous_start is None
                    or previous_end is None
                    or previous_end > left["start"]
                ):
                    left = None
                    expanded_start = narrow_spans[spec_index][0]
                else:
                    expanded_start = max(expanded_start, (previous_end + left["start"]) / 2.0)
        right_last = right["token_index"] if right is not None else None
        if right is not None:
            words = spec["alignment"]["words"]
            outer_index, outer_end = right["word_index"], right["end"]
            # When just one further word closes a short clause, place the seam
            # in its natural pause. A cut between the last two words can move
            # a noticeably long gap into the middle of the sentence.
            following = right_last + 1
            if following < len(tokens) and outer_index + 1 < len(words):
                token = tokens[following]
                final = _context_candidate(words, outer_index + 1, duration, right["start"], outer_end)
                if (final and final[0] >= outer_end and final[1] - expanded_start <= 2.5
                        and re.search(r'[.!?…][»"”)]*$', token.group())
                        and _context_boundary_is_clean(transcript, tokens, right_last, right_last, following, "right")
                        and _spoken_key(_word_text(words[outer_index + 1])) == _spoken_key(token.group())
                        and following not in seen_tokens
                        and not any(_intervals_overlap(token.start(), token.end(), a, b) for a, b in reserved_matches)):
                    right_last, outer_index, outer_end = following, outer_index + 1, final[1]
            expanded_end = min(duration, outer_end + WORD_MARGIN_SECONDS)
            if outer_index + 1 < len(words):
                next_word = words[outer_index + 1]
                next_start = _word_seconds(next_word, "start")
                next_end = _word_seconds(next_word, "end")
                if next_start is None or next_end is None or outer_end > next_start:
                    right = None
                    expanded_end = narrow_spans[spec_index][1]
                else:
                    expanded_end = min(expanded_end, (outer_end + next_start) / 2.0)
        if left is None and right is None:
            continue
        if not (isfinite(expanded_start) and isfinite(expanded_end) and 0 <= expanded_start < expanded_end <= duration):
            continue
        # Never let an optional window include another narrow edit.  This also
        # handles adjacent selected phrases without trying to merge them.
        if any(
            other_index != spec_index
            and _intervals_overlap(expanded_start, expanded_end, other_start, other_end)
            for other_index, (other_start, other_end) in enumerate(narrow_spans)
        ):
            continue
        # Keep the already bounded revised FIM prompt as the third context
        # value.  The renderer may retry with the phrase-only window, while
        # the original full/local prompt remains the safest first attempt.
        expanded_target = spec["local_text"]
        expected_parts = []
        if left is not None:
            expected_parts.extend(_spoken_parts(tokens[left["token_index"]].group()))
        expected_parts.extend(_spoken_parts(spec["replacement"]))
        if right is not None:
            for token in tokens[right["token_index"]:right_last + 1]:
                expected_parts.extend(_spoken_parts(token.group()))
        expected_phrase = " ".join(expected_parts).strip()
        if not expanded_target.strip() or not expected_phrase:
            continue
        proposed[spec_index] = (
            float(expanded_start),
            float(expanded_end),
            expanded_target,
            expected_phrase,
        )

    # Outer margins may still overlap two otherwise distinct optional windows.
    # Reject both context records rather than silently making one edit claim the
    # other's samples.
    previous_index = None
    previous = None
    for index, current in sorted(proposed.items(), key=lambda item: (item[1][0], item[1][1])):
        if previous is not None and _intervals_overlap(previous[0], previous[1], current[0], current[1]):
            proposed.pop(previous_index, None)
            proposed.pop(index, None)
            previous_index = None
            previous = None
            continue
        previous_index = index
        previous = current

    result = []
    for spec_index, spec in enumerate(specs):
        narrow = (
            float(spec["span"][0]),
            float(spec["span"][1]),
            spec["local_text"],
            spec["replacement"],
        )
        context = proposed.get(spec_index)
        result.append(narrow + (context,) if context is not None else narrow)
    return result


def _normalize_edit_scope(edit_scope):
    """Normalize the optional editor scope without changing the legacy default."""
    value = str(edit_scope or EDIT_SCOPE_WORD_CONTEXT).strip().casefold()
    if value in {"word context", "word", "context"}:
        return EDIT_SCOPE_WORD_CONTEXT
    if value in {"pause to pause", "pause", "pause-to-pause"}:
        return EDIT_SCOPE_PAUSE
    raise ValueError(
        "edit_scope must be 'Word context' or 'Pause to pause'"
    )


def _pause_intervals(word_times, duration):
    """Return finite, ordered quiet intervals from a transcription payload."""
    if not isinstance(word_times, dict):
        return ()
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        return ()
    if not isfinite(duration) or duration <= 0:
        return ()
    values = word_times.get("pause_spans") or ()
    intervals = []
    for item in values:
        try:
            if len(item) < 2:
                continue
            start, end = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not isfinite(start) or not isfinite(end):
            continue
        start = min(max(start, 0.0), duration)
        end = min(max(end, 0.0), duration)
        if end > start:
            intervals.append((start, end))
    intervals.sort()
    return tuple(intervals)


def _pause_core_bounds(spec):
    """Return ``(first, last, start, end, words)`` for one selected spec."""
    alignment = spec.get("alignment") or {}
    match_index = spec.get("match_index")
    try:
        first, last = alignment["matches"][match_index]
        words = alignment["words"]
        core = alignment["cores"][match_index]
        start, end = float(core[0]), float(core[1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if not (0 <= first <= last < len(words) and isfinite(start) and isfinite(end) and start < end):
        return None
    return first, last, start, end, words


def _nearest_pause_boundaries(start, end, pauses, duration):
    """Choose quiet edges nearest to a selected acoustic core.

    ASR timestamps can run beyond the audible word. Always use the waveform
    edge for the cut, including when the next pause lasts several seconds.
    """
    before = [
        (index, pause)
        for index, pause in enumerate(pauses)
        if pause[0] <= start + PAUSE_MATCH_TOLERANCE_SECONDS
    ]
    after = [
        (index, pause)
        for index, pause in enumerate(pauses)
        if pause[1] >= end - PAUSE_MATCH_TOLERANCE_SECONDS
    ]
    left_index, left_pause = (max(before, key=lambda item: (item[1][1], item[1][0]))
                              if before else (None, None))
    right_index, right_pause = (min(after, key=lambda item: (item[1][0], item[1][1]))
                                if after else (None, None))

    # Do not let a pause after the target masquerade as its left boundary, or
    # vice versa, when a clip contains only one measured interval.
    if left_pause is not None and left_pause[0] > end:
        left_index, left_pause = None, None
    if right_pause is not None and right_pause[1] < start:
        right_index, right_pause = None, None

    if left_pause is None:
        left = 0.0
    else:
        # Keep a small, measured amount of quiet on the source side of the
        # seam.  The inset is capped to half the quiet span so short pauses
        # remain usable and long pauses are never consumed wholesale.
        inset = min(0.06, (left_pause[1] - left_pause[0]) / 2.0)
        left = left_pause[1] - inset
    if right_pause is None:
        right = duration
    else:
        inset = min(0.06, (right_pause[1] - right_pause[0]) / 2.0)
        right = right_pause[0] + inset
    left = min(max(float(left), 0.0), duration)
    right = min(max(float(right), 0.0), duration)
    return left_index, right_index, left, right, left_pause, right_pause


def _alignment_token_map(transcript, words):
    """Map raw/e2e acoustic words to formatted transcript token indices.

    GigaAM's raw and e2e heads can disagree on punctuation and occasionally on
    one spelling.  Greedy normalized-token matching keeps the acoustic timing
    authoritative while retaining the formatted transcript's punctuation.
    """
    tokens = _token_spans(transcript)
    mapping = {}
    cursor = 0
    for word_index, word in enumerate(words):
        key = _spoken_key(_word_text(word))
        if not key or cursor >= len(tokens):
            continue
        found = None
        for token_index in range(cursor, min(len(tokens), cursor + 8)):
            if _spoken_key(tokens[token_index].group()) == key:
                found = token_index
                break
        if found is None:
            found = cursor
        mapping[word_index] = found
        cursor = found + 1
    return tokens, mapping


def _replace_match_text(transcript, start, end, replacements):
    """Apply selected regex replacements inside one transcript character span."""
    pieces = []
    cursor = int(start)
    for match, replacement in sorted(replacements, key=lambda item: (item[0].start(), item[0].end())):
        match_start, match_end = match.span()
        if match_end <= start or match_start >= end:
            continue
        if match_start < start or match_end > end:
            continue
        pieces.append(transcript[cursor:match_start])
        pieces.append(str(replacement))
        cursor = match_end
    pieces.append(transcript[cursor:end])
    return "".join(pieces).strip()


def _pause_edit_plans(transcript, specs, reserved_matches=None):
    """Plan grouped pause-to-pause edits and safe Word-context fallbacks.

    The returned tuple is ``(plans, statuses)``.  A pause plan is a six-item
    tuple whose fifth item repeats the exact pause window and whose sixth item
    is the ``"pause"`` tag consumed by the bridge.  Any ambiguous group is
    intentionally narrowed through the existing contextual planner and gets a
    visible status reason.
    """
    if not specs:
        return (), ()
    reserved_matches = tuple(reserved_matches or ())
    duration = None
    for spec in specs:
        alignment = spec.get("alignment") or {}
        try:
            candidate = float(alignment.get("duration"))
        except (TypeError, ValueError):
            candidate = None
        if candidate is not None and isfinite(candidate) and candidate > 0:
            duration = candidate
            break
    if duration is None:
        fallback = tuple(_contextual_edit_plans(transcript, specs, reserved_matches=reserved_matches))
        return fallback, ("Pause to pause fallback: missing audio duration; using Word context.",)
    pauses = _pause_intervals(
        next((spec.get("alignment") for spec in specs if spec.get("alignment")), {}),
        duration,
    )
    if not pauses:
        fallback = tuple(_contextual_edit_plans(transcript, specs, reserved_matches=reserved_matches))
        return fallback, ("Pause to pause fallback: no measured quiet intervals; using Word context.",)

    infos = []
    for spec in specs:
        core = _pause_core_bounds(spec)
        if core is None:
            infos.append((spec, None))
            continue
        first, last, start, end, words = core
        boundaries = _nearest_pause_boundaries(start, end, pauses, duration)
        infos.append((spec, {
            "first": first,
            "last": last,
            "start": start,
            "end": end,
            "words": words,
            "boundaries": boundaries,
        }))

    groups = {}
    for spec, info in infos:
        if info is None:
            key = ("fallback", id(spec))
        else:
            left_index, right_index, _left, _right, _left_pause, _right_pause = info["boundaries"]
            key = (left_index, right_index)
        groups.setdefault(key, []).append((spec, info))

    plans = []
    statuses = []
    tokens = _token_spans(transcript)
    long_form = _is_long_transcript(transcript, {"duration": duration})
    all_replacements = [
        (spec["match"], spec["replacement"])
        for spec in specs
        if spec.get("match") is not None
    ]
    full_revised_prompt = _replace_match_text(
        transcript,
        0,
        len(transcript),
        all_replacements,
    )
    all_selected_spans = {
        tuple(spec["match"].span())
        for spec in specs
        if spec.get("match") is not None
    }
    for group_items in groups.values():
        group_specs = [item[0] for item in group_items]
        group_infos = [item[1] for item in group_items]
        info = next((item for item in group_infos if item is not None), None)
        reason = None
        if info is None:
            reason = "selected occurrence could not be aligned"
        else:
            left_index, right_index, left, right, left_pause, right_pause = info["boundaries"]
            words = info["words"]
            if reason is None:
                if any(pause[0] <= 0 and pause[1] >= duration for pause in pauses):
                    reason = "pause segment covers the full clip; no voice context remains"
                elif left_index is not None and left_index == right_index:
                    reason = "selected core lies in one quiet interval; boundaries are ambiguous"
                elif not (isfinite(left) and isfinite(right) and 0 <= left < right <= duration):
                    reason = "quiet boundaries are invalid"
                elif right - left > PAUSE_MAX_SEGMENT_SECONDS:
                    reason = "quiet segment is too long for a bounded FIM prompt"
                elif not any(
                    (a + b) / 2 < left or (a + b) / 2 > right
                    for word in words
                    if (a := _word_seconds(word, "start")) is not None
                    and (b := _word_seconds(word, "end")) is not None
                ):
                    reason = "no original voice remains outside the segment"
                else:
                    mapped_tokens, token_map = _alignment_token_map(transcript, words)
                    segment_token_indices = []
                    for index, word in enumerate(words):
                        if index not in token_map:
                            continue
                        word_start = _word_seconds(word, "start")
                        word_end = _word_seconds(word, "end")
                        if word_start is not None and word_end is not None:
                            if left <= (word_start + word_end) / 2.0 <= right:
                                segment_token_indices.append(token_map[index])
                    for selected_info in group_infos:
                        if selected_info is None:
                            continue
                        for index in range(selected_info["first"], selected_info["last"] + 1):
                            if index in token_map:
                                segment_token_indices.append(token_map[index])
                    selected_matches = [spec["match"] for spec in group_specs]
                    if segment_token_indices:
                        first_token = max(0, min(segment_token_indices))
                        last_token = min(len(mapped_tokens) - 1, max(segment_token_indices))
                        text_start = mapped_tokens[first_token].start()
                        text_end = mapped_tokens[last_token].end()
                    else:
                        match_spans = [spec["match"].span() for spec in group_specs]
                        text_start = min(span[0] for span in match_spans)
                        text_end = max(span[1] for span in match_spans)
                    # Keep a selected match in the segment even if its ASR
                    # token was dropped by one head.
                    text_start = min(text_start, *(match.start() for match in selected_matches))
                    text_end = max(text_end, *(match.end() for match in selected_matches))
                    if text_end <= text_start:
                        reason = "pause segment has no transcript text"
                    else:
                        word_count = len(re.findall(r"\S+", transcript[text_start:text_end]))
                        if word_count > PAUSE_MAX_SEGMENT_WORDS:
                            reason = "pause segment exceeds the bounded prompt size"
                        else:
                            # Never consume another occurrence that the user
                            # left unselected.  This is especially important
                            # when two repeats fall in one long speech take.
                            for reserved in reserved_matches:
                                try:
                                    reserved_span = (int(reserved[0]), int(reserved[1]))
                                except (TypeError, ValueError, IndexError):
                                    continue
                                if reserved_span in all_selected_spans:
                                    continue
                                if text_start <= reserved_span[0] and reserved_span[1] <= text_end:
                                    reason = "an unselected occurrence lies in the same pause group"
                                    break

                        if reason is None:
                            replacements = [
                                (spec["match"], spec["replacement"])
                                for spec in group_specs
                            ]
                            prompt = _replace_match_text(transcript, text_start, text_end, replacements)
                            expected = " ".join(_spoken_parts(prompt)).strip()
                            if not prompt or not expected:
                                reason = "pause segment has no usable expected phrase"
                            else:
                                # Short clips retain the legacy full revised
                                # prompt so Drama 3 sees the whole utterance;
                                # long-form audio stays bounded to this pause
                                # segment and its nearby words.
                                target_prompt = prompt if long_form else full_revised_prompt
                                context = (float(left), float(right), target_prompt, expected)
                                plans.append((float(left), float(right), target_prompt, expected, context, "pause"))
                                statuses.append(
                                    f"Pause to pause: {left:.3f}–{right:.3f} s · {expected}"
                                )
        if reason is not None:
            fallback = _contextual_edit_plans(
                transcript,
                group_specs,
                reserved_matches=reserved_matches,
            )
            plans.extend(fallback)
            statuses.append(
                "Pause to pause fallback for "
                + ", ".join(str(spec.get("replacement", "")).strip() for spec in group_specs)
                + f": {reason}; using Word context."
            )

    plans = tuple(sorted(plans, key=lambda item: (float(item[0]), float(item[1]), str(item[2]))))
    return plans, tuple(statuses)


def _plan_interval(item):
    """Return the actual editable interval represented by one plan item."""
    try:
        context = item[4] if len(item) >= 5 else None
    except (TypeError, IndexError):
        context = None
    if isinstance(context, tuple) and len(context) >= 4:
        return float(context[0]), float(context[1])
    return float(item[0]), float(item[1])


def _transcript_span_for_interval(transcript, alignment, start, end, fallback=None):
    """Map an acoustic phrase interval back to formatted transcript text.

    Word timestamps are authoritative for the audio edit, but the editor must
    preserve punctuation and quote delimiters from the formatted transcript.
    Mapping through the acoustic words (rather than searching the string)
    keeps repeated phrases tied to their own occurrence.
    """
    fallback = fallback or (0, 0)
    try:
        words = alignment["words"]
        mapped_tokens, token_map = _alignment_token_map(transcript, words)
    except (KeyError, TypeError):
        return int(fallback[0]), int(fallback[1])
    indices = []
    for word_index, word in enumerate(words):
        token_index = token_map.get(word_index)
        if token_index is None or token_index >= len(mapped_tokens):
            continue
        word_start = _word_seconds(word, "start")
        word_end = _word_seconds(word, "end")
        if word_start is None or word_end is None:
            continue
        midpoint = (word_start + word_end) / 2.0
        if float(start) <= midpoint <= float(end):
            indices.append(token_index)
    if not indices:
        return int(fallback[0]), int(fallback[1])
    first = max(0, min(indices))
    last = min(len(mapped_tokens) - 1, max(indices))
    text_start = mapped_tokens[first].start()
    text_end = mapped_tokens[last].end()
    return int(text_start), int(text_end)


def _expand_outer_quotes(transcript, start, end):
    """Keep directly adjacent dialogue quote delimiters in an editable span."""
    start, end = int(start), int(end)
    opening = "\"“«„‹「『"
    closing = "\"”»‟›」』"
    while start > 0 and transcript[start - 1] in opening:
        start -= 1
    while end < len(transcript) and transcript[end] in closing:
        end += 1
    return start, end


def _append_row_error(row, message):
    """Attach one actionable error without erasing a more useful one."""
    message = str(message).strip()
    if not message:
        return
    current = str(row.get("error") or "").strip()
    if not current:
        row["error"] = message
    elif message not in current:
        row["error"] = current + " " + message


def _mark_stale_phrase_key(row, key):
    keys = row.setdefault("_stale_phrase_keys", [])
    if key not in keys:
        keys.append(key)


def _range_override_values_equal(first, second, tolerance=1e-7):
    """Compare two persisted ranges without treating JSON float noise as a conflict."""
    try:
        return (
            abs(float(first[0]) - float(second[0])) <= tolerance
            and abs(float(first[1]) - float(second[1])) <= tolerance
        )
    except (TypeError, ValueError, IndexError):
        return False


def _pause_plan_bounds(info):
    """Return measured pause bounds for one phrase descriptor, if available.

    ``_pause_edit_plans`` marks an actually grouped plan with the six-item
    ``(..., "pause")`` shape.  Contextual fallbacks deliberately keep their
    narrow word window, so they must not be widened merely because a saved
    range override exists.  Keeping this check next to range-override
    handling makes the distinction explicit and keeps Word context behavior
    unchanged.
    """
    if not isinstance(info, dict):
        return None
    plan = info.get("plan")
    if not isinstance(plan, (tuple, list)) or len(plan) != 6 or plan[5] != "pause":
        return None
    try:
        start, end = float(plan[0]), float(plan[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (isfinite(start) and isfinite(end) and 0 <= start < end):
        return None
    return start, end


def _pause_override_snap(info, start, end):
    """Snap an in-group manual range to its measured pause boundaries.

    The timeline range is a useful phrase-selection hint, but the edit scope
    promises a splice at quiet edges.  A range is therefore widened only when
    it still contains the selected acoustic core and lies inside the measured
    pause group.  Ranges outside that group are left untouched; silently
    jumping to another quiet interval could consume an unrelated phrase.
    """
    bounds = _pause_plan_bounds(info)
    if bounds is None:
        return None
    pause_start, pause_end = bounds
    try:
        start, end = float(start), float(end)
    except (TypeError, ValueError):
        return None
    if not (isfinite(start) and isfinite(end) and start < end):
        return None

    # A hand-drawn range must cover the selected occurrence's acoustic core;
    # otherwise it is a request for a different phrase, not a boundary hint.
    if not _pause_override_contains_core(info, start, end):
        return None

    # Do not let a stale/manual interval leap across a neighboring pause.  A
    # small tolerance absorbs JSON/UI rounding (the editor displays
    # hundredths while the persisted range may contain sample-accurate values);
    # the ASR matching tolerance is intentionally *not* reused here because
    # 220 ms could hide an actual bordering phoneme.
    tolerance = 0.025
    if start < pause_start - tolerance or end > pause_end + tolerance:
        return None
    return pause_start, pause_end


def _pause_override_contains_core(info, start, end):
    """Return whether a manual interval contains a selected core midpoint."""
    try:
        start, end = float(start), float(end)
    except (TypeError, ValueError):
        return False
    if not (isfinite(start) and isfinite(end) and start < end):
        return False
    for occurrence in info.get("occurrences") or ():
        try:
            core_start, core_end = occurrence["span"]
            midpoint = (float(core_start) + float(core_end)) / 2.0
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if start <= midpoint <= end:
            return True
    return False


def _manual_phrase_preserves_context(transcript, info, phrase, start, end):
    """Check that a literal phrase retains words outside the selected core.

    Snapping a Pause-to-pause range can include leading/trailing words.  A
    literal phrase override that contains only the originally selected word
    would otherwise delete those words when the bridge replaces the wider
    interval.  Require all unselected source tokens to remain, in order, while
    allowing the selected token(s) themselves to change.
    """
    try:
        first, last = _transcript_span_for_interval(
            transcript,
            info.get("alignment"),
            start,
            end,
            fallback=(int(info.get("char_start", 0)), int(info.get("char_end", 0))),
        )
    except (TypeError, ValueError):
        return False
    if first >= last:
        return False

    selected_spans = []
    for occurrence in info.get("occurrences") or ():
        try:
            selected_spans.append(tuple(int(value) for value in occurrence["match"].span()))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    required = []
    for token in _token_spans(transcript):
        if token.start() < first or token.end() > last:
            continue
        if any(token.start() < span_end and span_start < token.end()
               for span_start, span_end in selected_spans):
            continue
        token_key = _spoken_key(token.group())
        if token_key:
            required.append(token_key[0])
    if not required:
        return True
    available = list(_spoken_key(phrase))
    cursor = 0
    for expected in required:
        try:
            cursor = available.index(expected, cursor) + 1
        except ValueError:
            return False
    # Keep at least one literal token for each selected occurrence.  Besides
    # catching an omitted bordering repeat (``target target`` → ``target``),
    # this still permits a multi-word selected phrase to be shortened while
    # preserving every unselected context token.
    return len(available) - len(required) >= max(1, len(selected_spans))


def _range_override_duration(rows):
    """Return the common ASR duration used to validate persisted ranges."""
    durations = []
    for row in rows:
        alignment = row.get("_alignment") or {}
        try:
            duration = float(alignment.get("duration"))
        except (AttributeError, TypeError, ValueError):
            continue
        if isfinite(duration) and duration > 0:
            durations.append(duration)
    if not durations:
        return None
    # All rows in one bridge invocation are aligned against the same source,
    # but retaining the smallest finite duration is safer for legacy payloads
    # with one stale/mismatched alignment head.
    return min(durations)


def _phrase_specs(transcript, rows, selected_only=False):
    """Build one source spec per unique timed occurrence across all rows."""
    unique = {}
    for row in rows:
        matches = row.get("_matches") or ()
        spans = row.get("_spans") or ()
        alignment = row.get("_alignment")
        for index, match in enumerate(matches):
            if selected_only and index not in row.get("_selected", ()):
                continue
            if index < len(spans):
                start, end = spans[index]
            else:
                start = end = 0.0
            key = (
                int(match.start()),
                int(match.end()),
                round(float(start), 6),
                round(float(end), 6),
            )
            if key in unique:
                continue
            unique[key] = {
                "match": match,
                "match_index": index,
                "span": (float(start), float(end)),
                # The source text is used only to discover the natural phrase
                # segment.  Actual selected replacements are applied later.
                "local_text": transcript,
                "replacement": match.group(),
                "alignment": alignment,
            }
    return tuple(unique.values())




def _prepare_phrase_metadata(transcript, rows, word_times, edit_scope):
    """Attach editable phrase metadata to every public timed match.

    The first pass deliberately uses the original source spelling for every
    occurrence.  This makes ``phrase_key`` independent of the current Replace
    field and lets a later selection change reuse the same identity safely.
    The public ``phrase_text`` is then rebuilt with only the currently selected
    automatic replacements; a manual override is never written into that
    default value.
    """
    active_selection = any(row.get("_selected") for row in rows)
    specs = _phrase_specs(transcript, rows, selected_only=active_selection)
    # Every occurrence remains reserved, even when only one repeat is being
    # edited.  This prevents contextual/pause planning from consuming an
    # unselected repeat into the selected phrase window.
    reserved_matches = tuple(
        match.span()
        for row in rows
        for match in row.get("_matches", ())
    )
    plans = ()
    statuses = ()
    if specs and any(spec.get("alignment") for spec in specs):
        try:
            if edit_scope == EDIT_SCOPE_PAUSE:
                plans, statuses = _pause_edit_plans(
                    transcript,
                    specs,
                    reserved_matches=reserved_matches,
                )
            else:
                plans = tuple(
                    _contextual_edit_plans(
                        transcript,
                        specs,
                        reserved_matches=reserved_matches,
                    )
                )
        except (TypeError, ValueError, KeyError):
            # A malformed/legacy alignment must not break the old editor.  The
            # narrow regex span remains a valid identity and is surfaced as
            # the editable region.
            plans = ()
            statuses = ()

    descriptors = {}
    occurrence_infos = {}
    for spec in specs:
        match = spec["match"]
        narrow_start, narrow_end = spec["span"]
        chosen_plan = None
        # A pause plan can cover multiple source matches; contextual plans are
        # one-to-one.  Choose the smallest containing plan for a repeated
        # occurrence so an unrelated wide fallback cannot steal its key.
        candidates = []
        exact = []
        for plan_index, item in enumerate(plans):
            try:
                interval_start, interval_end = _plan_interval(item)
            except (TypeError, ValueError, IndexError):
                continue
            # Contextual planner items retain the original narrow span in
            # their first two fields.  Prefer that exact association before
            # considering broad pause/group containment; otherwise a wide
            # first phrase can capture a later repeated word's midpoint.
            try:
                raw_start, raw_end = float(item[0]), float(item[1])
                if abs(raw_start - float(narrow_start)) < 1e-6 and abs(raw_end - float(narrow_end)) < 1e-6:
                    exact.append((plan_index, item))
            except (TypeError, ValueError, IndexError):
                pass
            midpoint = (float(narrow_start) + float(narrow_end)) / 2.0
            if (
                interval_start - PAUSE_MATCH_TOLERANCE_SECONDS <= midpoint <= interval_end + PAUSE_MATCH_TOLERANCE_SECONDS
                and interval_start <= interval_end
            ):
                candidates.append((interval_end - interval_start, plan_index, item))
        if exact:
            chosen_plan = min(exact, key=lambda item: item[0])[1]
        elif candidates:
            chosen_plan = min(candidates, key=lambda item: (item[0], item[1]))[2]
        if chosen_plan is None:
            phrase_start, phrase_end = float(narrow_start), float(narrow_end)
            plan_context = None
        else:
            phrase_start, phrase_end = _plan_interval(chosen_plan)
            try:
                plan_context = chosen_plan[4] if len(chosen_plan) >= 5 else None
            except (TypeError, IndexError):
                plan_context = None
        alignment = spec.get("alignment")
        char_start, char_end = _transcript_span_for_interval(
            transcript,
            alignment,
            phrase_start,
            phrase_end,
            fallback=match.span(),
        )
        char_start, char_end = _expand_outer_quotes(transcript, char_start, char_end)
        if char_end <= char_start:
            char_start, char_end = match.span()
        source_text = transcript[char_start:char_end].strip() or match.group()
        identity_source = source_text
        if alignment is None and abs(float(phrase_start) - float(phrase_end)) < 1e-9:
            # Legacy batch payloads without ASR timing cannot safely use a
            # shared zero-length identity for repeated words.  Character
            # offsets are the only stable occurrence discriminator available.
            identity_source = f"{source_text}#{match.start()}:{match.end()}"
        identity = _phrase_key(edit_scope, identity_source, phrase_start, phrase_end)
        info = descriptors.get(identity)
        if info is None:
            info = {
                "phrase_key": identity,
                # Keep the natural planner interval immutable.  Persisted
                # range overrides update only phrase_start/phrase_end below;
                # phrase_key must continue to identify this original segment.
                "auto_start": float(phrase_start),
                "auto_end": float(phrase_end),
                "phrase_start": float(phrase_start),
                "phrase_end": float(phrase_end),
                "char_start": int(char_start),
                "char_end": int(char_end),
                "source_text": source_text,
                "alignment": alignment,
                "scope": edit_scope,
                "plan_context": plan_context,
                "plan": chosen_plan,
                "occurrences": [],
            }
            descriptors[identity] = info
        # If two rows reach the same pause group through slightly different
        # ASR heads, retain the broadest transcript slice while preserving the
        # timing identity.  This keeps punctuation/quotes shared as promised.
        else:
            info["char_start"] = min(info["char_start"], int(char_start))
            info["char_end"] = max(info["char_end"], int(char_end))
            info["source_text"] = transcript[info["char_start"]:info["char_end"]].strip() or info["source_text"]
        occurrence = {
            "row": None,
            "index": spec["match_index"],
            "match": match,
            "span": spec["span"],
            "info": info,
        }
        info["occurrences"].append(occurrence)
        occurrence_infos[
            (
                int(match.start()),
                int(match.end()),
                round(float(narrow_start), 6),
                round(float(narrow_end), 6),
            )
        ] = info

    # Attach occurrences to all public rows, including Find-only rows.  The
    # same info object is intentionally shared by every row that maps to one
    # pause segment.
    for row in rows:
        row["_phrase_infos"] = []
        matches = row.get("_matches") or ()
        spans = row.get("_spans") or ()
        for index, match in enumerate(matches):
            start, end = spans[index] if index < len(spans) else (0.0, 0.0)
            identity_source = match.group()
            if row.get("_alignment") is None and abs(float(start) - float(end)) < 1e-9:
                identity_source = f"{identity_source}#{match.start()}:{match.end()}"
            identity = _phrase_key(edit_scope, identity_source, start, end)
            # Match the richer descriptor by source span first; the fallback
            # key handles no-timestamp legacy payloads.
            info = occurrence_infos.get(
                (
                    int(match.start()),
                    int(match.end()),
                    round(float(start), 6),
                    round(float(end), 6),
                )
            )
            if info is None:
                # A canonical pause/group identity may already have a richer
                # selected descriptor.  Reuse it instead of replacing the
                # descriptor in ``descriptors`` when attaching a deselected
                # occurrence.
                info = descriptors.get(identity)
            if info is None:
                info = {
                    "phrase_key": identity,
                    "auto_start": float(start),
                    "auto_end": float(end),
                    "phrase_start": float(start),
                    "phrase_end": float(end),
                    "char_start": int(match.start()),
                    "char_end": int(match.end()),
                    "source_text": match.group(),
                    "scope": edit_scope,
                    "plan_context": None,
                    "plan": None,
                    "occurrences": [],
                }
                descriptors[identity] = info
                occurrence_infos[
                    (
                        int(match.start()),
                        int(match.end()),
                        round(float(start), 6),
                        round(float(end), 6),
                    )
                ] = info
            row["_phrase_infos"].append(info)

    # Determine the automatic replacement text for every segment.  Manual
    # phrase overrides are intentionally ignored here so the public default
    # remains a useful reset value for the browser.
    selected_replacements = {}
    replacement_matches = {}
    for row in rows:
        for index in row.get("_selected", ()):
            matches = row.get("_matches") or ()
            if index >= len(matches):
                continue
            match = matches[index]
            replacement = str(row.get("replacement") or "").strip()
            if replacement:
                selected_replacements.setdefault(match.span(), replacement)
                replacement_matches.setdefault(match.span(), match)
    ordered_replacements = sorted(
        (
            int(span[0]),
            int(span[1]),
            replacement_matches[span],
            replacement,
        )
        for span, replacement in selected_replacements.items()
    )
    replacement_starts = [item[0] for item in ordered_replacements]
    known_keys = set(descriptors)
    override_values = {}
    override_rows = {}
    for row in rows:
        overrides = row.get("_phrase_overrides") or {}
        for key, value in overrides.items():
            if key not in known_keys:
                _mark_stale_phrase_key(row, key)
                _append_row_error(
                    row,
                    f"Phrase override key {key!r} is stale; run Find Matches again for the current scope and wording.",
                )
                continue
            override_rows.setdefault(key, []).append(row)
            override_values.setdefault(key, set()).add(value)
    for key, values in override_values.items():
        if len(values) > 1:
            message = f"Conflicting phrase overrides for segment {key!r}; use one literal phrase for the shared segment."
            for row in override_rows.get(key, ()):
                row.setdefault("_phrase_override_error", message)
                _append_row_error(row, message)

    # Range overrides use the same stable original phrase key as text edits.
    # They are deliberately validated only after all descriptors exist so a
    # shared pause/group segment can accept one value from each participating
    # row and report a conflict when those values differ.
    range_values = {}
    range_rows = {}
    range_duration = _range_override_duration(rows)
    for row in rows:
        ranges = row.get("_range_overrides") or {}
        for key, value in ranges.items():
            if key not in known_keys:
                _mark_stale_phrase_key(row, key)
                _append_row_error(
                    row,
                    f"Range override key {key!r} is stale; run Find Matches again for the current scope and wording.",
                )
                continue
            try:
                start, end = float(value[0]), float(value[1])
            except (TypeError, ValueError, IndexError):
                # Shape/type errors are normally caught while decoding the
                # payload.  Keep this guard for callers constructing rows
                # directly in tests or through older plugin boundaries.
                _append_row_error(
                    row,
                    f"Range override for segment {key!r} must be a [startSec, endSec] pair.",
                )
                continue
            if not (isfinite(start) and isfinite(end) and start < end):
                _append_row_error(
                    row,
                    f"Range override for segment {key!r} must have finite start < end.",
                )
                continue
            if start < 0.0 or (range_duration is not None and end > range_duration):
                limit = f"0–{range_duration:.6f} s" if range_duration is not None else "the source duration"
                _append_row_error(
                    row,
                    f"Range override for segment {key!r} is outside the source bounds ({limit}).",
                )
                continue
            if range_duration is None:
                _append_row_error(
                    row,
                    f"Range override for segment {key!r} requires valid GigaAM timing duration.",
                )
                continue
            normalized = (float(start), float(end))
            range_rows.setdefault(key, []).append(row)
            range_values.setdefault(key, []).append(normalized)

    effective_ranges = {}
    for key, values in range_values.items():
        first = values[0]
        if any(not _range_override_values_equal(first, value) for value in values[1:]):
            message = f"Conflicting range overrides for segment {key!r}; use one shared time range."
            for row in range_rows.get(key, ()):
                row.setdefault("_range_override_error", message)
                _append_row_error(row, message)
            continue
        effective_ranges[key] = first

    # Apply a valid override to every occurrence descriptor that carries the
    # shared key.  In Pause-to-pause mode the manual interval is a selection
    # hint: when it stays within the same measured pause group, expose the
    # actual quiet boundaries to the bridge.  The original range remains in
    # ``row.range_overrides`` so the stable phrase identity and persisted UI
    # intent survive a round trip.
    for key, (start, end) in tuple(effective_ranges.items()):
        info = descriptors.get(key)
        if info is None:
            continue
        raw_start, raw_end = float(start), float(end)
        snapped = _pause_override_snap(info, raw_start, raw_end) if edit_scope == EDIT_SCOPE_PAUSE else None
        pause_bounds = _pause_plan_bounds(info) if edit_scope == EDIT_SCOPE_PAUSE else None
        if pause_bounds is not None and snapped is None:
            # A Pause-to-pause override that excludes the selected core or
            # leaps beyond its measured group would splice an unrelated
            # phrase.  Keep the raw value for diagnostics, but stop before the
            # bridge can render it and tell the editor how to recover.
            if not _pause_override_contains_core(info, raw_start, raw_end):
                message = (
                    f"Pause-to-pause range for segment {key!r} must include "
                    "the selected spoken core."
                )
            else:
                message = (
                    f"Pause-to-pause range for segment {key!r} must stay within "
                    f"the measured quiet group ({pause_bounds[0]:.3f}–{pause_bounds[1]:.3f} s)."
                )
            for row in range_rows.get(key, ()):
                _append_row_error(row, message)
        if snapped is not None:
            start, end = snapped
            effective_ranges[key] = (float(start), float(end))
            # A literal phrase is strict: if widening to a measured pause
            # would drop a bordering source word, fail this row explicitly
            # instead of silently deleting it in the bridge compositor.
            phrase_values = override_values.get(key) or ()
            if phrase_values and not any(
                _manual_phrase_preserves_context(transcript, info, phrase, start, end)
                for phrase in phrase_values
            ):
                message = (
                    f"Pause-to-pause range for segment {key!r} expands to "
                    f"{start:.3f}–{end:.3f} s; edit the literal phrase to keep "
                    "the bordering words, or choose Word context."
                )
                for row in range_rows.get(key, ()):
                    _append_row_error(row, message)
                # Keep the effective bounds on the descriptor for diagnostics,
                # but the row error prevents a render until the phrase is
                # made explicit and context-safe.
        info["phrase_start"] = float(start)
        info["phrase_end"] = float(end)
        if info.get("alignment") and not _range_override_values_equal(
            (start, end), (info["auto_start"], info["auto_end"])
        ):
            first, last = _transcript_span_for_interval(transcript, info["alignment"], start, end)
            # Keep the user's literal phrase authoritative. For an inferred
            # phrase, every selected substitution must fit in the timed text.
            if key not in override_values and any(
                occ["match"].span() in selected_replacements
                and not (first <= occ["match"].start() and occ["match"].end() <= last)
                for occ in info["occurrences"]
            ):
                for row in range_rows[key]:
                    _append_row_error(row, "Include the selected words in the interval or enter a custom generated phrase.")
            if first < last:
                info["char_start"], info["char_end"] = _expand_outer_quotes(transcript, first, last)

    for info in descriptors.values():
        first, last = info["char_start"], info["char_end"]
        left = bisect_left(replacement_starts, first)
        right = bisect_left(replacement_starts, last)
        replacements = [(match, value) for _, end, match, value in ordered_replacements[left:right]
                        if end <= last]
        info["phrase_text"] = _replace_match_text(transcript, first, last, replacements) or info["source_text"]

    # A custom interval must not steal another occurrence's samples.  Check
    # selected ranges against every known automatic occurrence (including
    # deselected repeats) and check all selected effective ranges against each
    # other.  Errors are attached to the rows carrying the offending override;
    # the batch executor then returns without rendering any edit.
    effective_occurrences = []
    for row in rows:
        matches = row.get("_matches") or ()
        infos = row.get("_phrase_infos") or ()
        for index, info in enumerate(infos):
            if index >= len(matches) or not info:
                continue
            selected = index in row.get("_selected", ())
            key = info.get("phrase_key")
            start = float(info.get("phrase_start", info.get("auto_start", 0.0)))
            end = float(info.get("phrase_end", info.get("auto_end", 0.0)))
            effective_occurrences.append((row, index, key, start, end, selected))
    selected_occurrences = [item for item in effective_occurrences if item[5]]
    for position, current in enumerate(selected_occurrences):
        current_row, current_index, current_key, current_start, current_end, _ = current
        for other in selected_occurrences[position + 1:]:
            other_row, other_index, other_key, other_start, other_end, _ = other
            if current_key == other_key:
                # One grouped segment may appear in multiple rows.  Identical
                # effective bounds are intentionally shared, not overlapping
                # edits that should be rejected.
                if _range_override_values_equal((current_start, current_end), (other_start, other_end)):
                    continue
            if _intervals_overlap(current_start, current_end, other_start, other_end):
                message = "Selected edit ranges overlap; choose non-overlapping time windows."
                _append_row_error(current_row, message)
                _append_row_error(other_row, message)
    for current in selected_occurrences:
        current_row, current_index, current_key, current_start, current_end, _ = current
        # Only custom ranges need the additional unselected-repeat guard;
        # natural automatic planner windows already passed their alignment
        # checks and legacy behavior must remain unchanged.
        if current_key not in effective_ranges:
            continue
        for other in effective_occurrences:
            other_row, other_index, other_key, other_start, other_end, other_selected = other
            if other_row is current_row and other_index == current_index:
                continue
            if other_selected and other_key == current_key:
                continue
            # Compare against automatic bounds for an unselected occurrence;
            # an unrelated persisted override must not hide a source collision.
            if not other_selected:
                other_info = (other_row.get("_phrase_infos") or ())[other_index]
                other_start = float(other_info.get("auto_start", other_start))
                other_end = float(other_info.get("auto_end", other_end))
            if _intervals_overlap(current_start, current_end, other_start, other_end):
                message = "Range override overlaps an unselected occurrence; select it or choose another window."
                _append_row_error(current_row, message)
                break

    # Public match fields are the only contract consumed by the Word Editor.
    for row in rows:
        for index, public_match in enumerate(row.get("matches") or ()):
            infos = row.get("_phrase_infos") or ()
            if index >= len(infos):
                continue
            info = infos[index]
            public_match.update(
                {
                    "phrase_key": info["phrase_key"],
                    "phrase_text": info.get("phrase_text") or info["source_text"],
                    "auto_start": float(info.get("auto_start", info["phrase_start"])),
                    "auto_end": float(info.get("auto_end", info["phrase_end"])),
                    "phrase_start": float(info["phrase_start"]),
                    "phrase_end": float(info["phrase_end"]),
                    "selected": index in row.get("_selected", ()),
                }
            )
        # Keep an exact copy for the planner; the public row is serialized by
        # Comfy and may be reconstructed by a plugin boundary.
        row["phrase_overrides"] = dict(row.get("_phrase_overrides") or {})
        row["range_overrides"] = {
            key: [float(value[0]), float(value[1])]
            for key, value in (row.get("_range_overrides") or {}).items()
            if isinstance(value, (list, tuple)) and len(value) == 2
        }
        if row.get("_stale_phrase_keys"):
            row["stale_phrase_keys"] = list(row["_stale_phrase_keys"])
        if row.get("_phrase_override_error"):
            row["phrase_override_error"] = row["_phrase_override_error"]
        if row.get("_range_override_error"):
            row["range_override_error"] = row["_range_override_error"]
        row["_phrase_override_values"] = {
            key: next(iter(values))
            for key, values in override_values.items()
            if len(values) == 1
        }
        row["_range_override_values"] = dict(effective_ranges)
        if statuses and edit_scope == EDIT_SCOPE_PAUSE and not row.get("status"):
            row["status"] = "; ".join(statuses)
    return descriptors, tuple(statuses)


def _preview_text(transcript, matches, spans, selected, tokens=None, pause_plan=(), statuses=()):
    lines = []
    selected_set = set(selected)
    tokens = _token_spans(transcript) if tokens is None else tokens
    for index, (match, span) in enumerate(zip(matches, spans), start=1):
        marker = " ★" if index - 1 in selected_set else ""
        context = _surrounding_text(transcript, match, tokens=tokens)
        detail = ""
        if index - 1 in selected_set and pause_plan:
            for item in pause_plan:
                try:
                    start, end, _prompt, expected = item[:4]
                except (TypeError, ValueError):
                    continue
                if float(start) <= float(span[0]) <= float(end):
                    detail = f" · segment {float(start):.3f}–{float(end):.3f} s: {expected}"
                    break
        lines.append(f"{index}. {span[0]:.3f}–{span[1]:.3f} s · {context}{detail}{marker}")
    if statuses:
        lines.append("\nStatus:\n" + "\n".join(str(status) for status in statuses))
    return "\n".join(lines)


def _transcribe_wave(wave, sample_rate):
    model_dir = _gigaam_model_dir()
    model = _load_gigaam(model_dir)
    samples = wave.detach().to(device="cpu", dtype=torch.float32).T.numpy()
    transcribe = model.transcribe if len(samples) <= 30 * sample_rate else model.transcribe_longform
    with TemporaryDirectory(prefix="comfy-gigaam-") as temp_dir:
        path = Path(temp_dir) / "input.wav"
        soundfile.write(path, samples, sample_rate, subtype="PCM_16")
        return transcribe(str(path), word_timestamps=True)


def trim_generated_context(source, start, end, generated, rate, expected_phrase):
    """Remove extra speech around the expected phrase when ASR confirms it."""
    total_samples = generated.shape[-1]
    if total_samples == 0:
        return generated
    generated_cpu = generated.detach().to(device="cpu", dtype=torch.float32).contiguous()
    if generated_cpu.ndim == 1:
        generated_cpu = generated_cpu.unsqueeze(0)
    context = round(1.25 * rate)
    before = source[:, max(0, start - context):start].mean(dim=0, keepdim=True).to(device="cpu", dtype=torch.float32)
    after = source[:, end:end + context].mean(dim=0, keepdim=True).to(device="cpu", dtype=torch.float32)
    probe = torch.cat((before, generated_cpu, after), dim=-1)
    words = tuple(_transcribe_wave(probe, rate)["raw"].words or ())
    pattern = _phrase_pattern(expected_phrase)
    origin = before.shape[-1] / rate
    limit = origin + total_samples / rate
    for first, last in _match_words(pattern, words):
        target_start = float(words[first].start)
        if not origin <= target_start < limit:
            continue
        trim_start, trim_end = 0, total_samples
        if first > 0:
            previous = words[first - 1]
            if origin <= previous.start < target_start and re.search(r"\w", previous.text):
                trim_start = round(max(0.0, target_start - origin - WORD_MARGIN_SECONDS) * rate)
        if last + 1 < len(words):
            target_end = float(words[last].end)
            following = words[last + 1]
            if target_start < target_end <= following.start < limit and re.search(r"\w", following.text):
                cutoff = min(following.start, target_end + WORD_MARGIN_SECONDS)
                trim_end = round((cutoff - origin) * rate)
        return generated[..., trim_start:trim_end]
    return generated

class Drama3GigaAMTranscribe(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="Drama3GigaAMTranscribe",
            display_name="GigaAM-v4 · Local transcription",
            category="T8/Drama3/Bridge",
            inputs=[io.Audio.Input("audio")],
            outputs=[io.String.Output(display_name="transcript"), WordTimes.Output(display_name="word timestamps")],
        )

    @classmethod
    def execute(cls, audio):
        if not isinstance(audio, dict) or "waveform" not in audio or "sample_rate" not in audio:
            raise ValueError("GigaAM-v4 expects a ComfyUI AUDIO object with waveform and sample_rate")
        wave = audio["waveform"]
        sample_rate = audio["sample_rate"]
        if (
            not isinstance(wave, torch.Tensor)
            or wave.ndim != 3
            or wave.shape[0] != 1
            or wave.shape[1] < 1
            or wave.shape[-1] == 0
        ):
            raise ValueError("GigaAM-v4 expects one nonempty audio clip")
        if type(sample_rate) is not int or not 1_000 <= sample_rate <= 192_000:
            raise ValueError("GigaAM-v4 received an invalid sample_rate")
        if not torch.isfinite(wave).all():
            raise ValueError("GigaAM-v4 input audio contains NaN or infinity")
        result = _transcribe_wave(wave[0], sample_rate)
        times = {head: tuple(item.words or ()) for head, item in result.items()}
        times["duration"] = wave.shape[-1] / sample_rate
        # Keep a compact view of the exact source samples alongside ASR
        # timings.  The Replace node receives only this custom payload, so the
        # timeline must be produced before the waveform leaves Transcribe.
        times["timeline"] = build_timeline(wave[0], sample_rate, result, folder_paths.get_temp_directory())
        # Pause detection is intentionally performed on the original source
        # waveform, not the temporary PCM16 transcription file.  This keeps
        # edit windows tied to the exact samples later consumed by the bridge.
        from .pauses import find_pauses

        times["pause_spans"] = tuple(find_pauses(wave[0], sample_rate))
        return io.NodeOutput(result["e2e"].text.strip(), times)


def _show_without_edit(transcript, preview, replacement_word, ui=None):
    blocked = ExecutionBlocker(None)
    return io.NodeOutput(
        transcript,
        blocked,
        blocked,
        preview,
        replacement_word,
        blocked,
        ui=ui,
    )


def _batch_ui(rows, kind, timeline=None, edit_scope=None):
    """Return one Word Editor event with rows and the source timeline."""
    payload = {
        "rows": rows,
        "kind": kind,
        "timeline": timeline or {"duration": 0.0, "peaks": [], "words": []},
    }
    if edit_scope:
        payload["edit_scope"] = str(edit_scope)
    return {"drama3_matches": [payload]}


def _batch_row(
    index,
    find="",
    replacement="",
    selection="",
    matches=(),
    error="",
    status="",
    phrase_overrides=None,
    stale_phrase_keys=None,
    phrase_override_error=None,
    range_overrides=None,
    range_override_error=None,
):
    row = {
        "index": index,
        "find": find,
        "replacement": replacement,
        "selection": selection,
        "matches": list(matches),
        "error": error,
        "status": status,
    }
    if phrase_overrides:
        row["phrase_overrides"] = dict(phrase_overrides)
    if range_overrides:
        row["range_overrides"] = {
            key: [float(value[0]), float(value[1])]
            for key, value in range_overrides.items()
        }
    if stale_phrase_keys:
        row["stale_phrase_keys"] = list(stale_phrase_keys)
    if phrase_override_error:
        row["phrase_override_error"] = str(phrase_override_error)
    if range_override_error:
        row["range_override_error"] = str(range_override_error)
    return row


def _batch_preview(rows, kind, revised=None):
    """Build the compact status shown by the existing PreviewAny socket."""
    lines = []
    for row in rows:
        label = f"Row {row['index']}: {row['find']} → {row['replacement']}"
        if row["error"]:
            lines.append(f"{label}\n  ERROR: {row['error']}")
            continue
        if not row["matches"]:
            lines.append(f"{label}\n  No matches")
            continue
        selected = set(row.get("_selected", ()))
        details = []
        for match in row["matches"]:
            marker = " ★" if match["number"] - 1 in selected else ""
            details.append(
                f"  {match['number']}. {match['start']:.3f}–{match['end']:.3f} s · "
                f"{match['context']}{marker}"
            )
        status = str(row.get("status") or "").strip()
        if status:
            details.append(f"  Status: {status}")
        lines.append(f"{label}\n" + "\n".join(details))
    if revised is not None and kind == "replace":
        lines.append(f"\nRevised transcript:\n{revised}")
    return "\n".join(lines)


def _batch_matches(transcript, rows_input, word_times, mode, occurrence, edit_scope=EDIT_SCOPE_WORD_CONTEXT):
    """Resolve JSON replacement rows against the original transcript.

    The returned internal row dictionaries retain match objects and selected
    indices for plan construction; only their public subset is sent to the UI.
    """
    tokens = _token_spans(transcript)
    long_form = _is_long_transcript(transcript, word_times or {})
    resolved = []
    for input_index, payload in enumerate(rows_input, start=1):
        if not isinstance(payload, dict):
            resolved.append(
                _batch_row(
                    input_index,
                    error="Each replacement row must be an object with find, replace, and selection strings.",
                )
            )
            continue
        raw_find = payload.get("find", "")
        raw_replace = payload.get("replace", "")
        raw_selection = payload.get("selection", "")
        raw_overrides = payload.get("phrase_overrides", {})
        raw_ranges = payload.get("range_overrides", {})
        if raw_overrides is None:
            raw_overrides = {}
        if raw_ranges is None:
            raw_ranges = {}
        if not isinstance(raw_overrides, dict):
            resolved.append(
                _batch_row(
                    input_index,
                    find=raw_find if isinstance(raw_find, str) else "",
                    replacement=raw_replace if isinstance(raw_replace, str) else "",
                    selection=raw_selection if isinstance(raw_selection, str) else "",
                    error="phrase_overrides must be an object keyed by phrase_key.",
                )
            )
            continue
        if not isinstance(raw_ranges, dict):
            resolved.append(
                _batch_row(
                    input_index,
                    find=raw_find if isinstance(raw_find, str) else "",
                    replacement=raw_replace if isinstance(raw_replace, str) else "",
                    selection=raw_selection if isinstance(raw_selection, str) else "",
                    error="range_overrides must be an object keyed by phrase_key.",
                    phrase_overrides={
                        key: value for key, value in raw_overrides.items()
                        if isinstance(key, str) and isinstance(value, str) and value.strip()
                    },
                )
            )
            continue
        normalized_overrides = {}
        override_error = ""
        for raw_key, raw_value in raw_overrides.items():
            if not isinstance(raw_key, str) or not isinstance(raw_value, str):
                override_error = "phrase_overrides keys and values must be strings."
                break
            value = raw_value.strip()
            if not value:
                override_error = "phrase_overrides values must be nonempty literal phrases; remove a key to reset it."
                break
            normalized_overrides[raw_key] = value
        normalized_ranges = {}
        range_error = ""
        for raw_key, raw_value in raw_ranges.items():
            if not isinstance(raw_key, str):
                range_error = "range_overrides keys must be strings."
                break
            if not isinstance(raw_value, (list, tuple)) or len(raw_value) != 2:
                range_error = "range_overrides values must be [startSec, endSec] pairs."
                break
            if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in raw_value):
                range_error = "range_overrides values must contain numeric seconds."
                break
            start, end = float(raw_value[0]), float(raw_value[1])
            if not (isfinite(start) and isfinite(end)):
                range_error = "range_overrides values must contain finite seconds."
                break
            normalized_ranges[raw_key] = (start, end)
        if not all(isinstance(value, str) for value in (raw_find, raw_replace, raw_selection)):
            resolved.append(
                _batch_row(
                    input_index,
                    find=raw_find if isinstance(raw_find, str) else "",
                    replacement=raw_replace if isinstance(raw_replace, str) else "",
                    selection=raw_selection if isinstance(raw_selection, str) else "",
                    error="find, replace, and selection must be strings.",
                    phrase_overrides=normalized_overrides,
                    range_overrides=normalized_ranges,
                )
            )
            continue
        find = raw_find.strip()
        replacement = raw_replace.strip()
        selection = raw_selection.strip()
        if (
            not find
            and not replacement
            and not selection
            and not normalized_overrides
            and not normalized_ranges
            and not override_error
            and not range_error
        ):
            # Empty UI rows are intentionally ignored.  Keep the original
            # array index on every nonempty row below.
            continue
        row = _batch_row(
            input_index,
            find,
            replacement,
            selection,
            phrase_overrides=normalized_overrides,
            range_overrides=normalized_ranges,
        )
        row["_phrase_overrides"] = normalized_overrides
        row["_range_overrides"] = normalized_ranges
        if override_error or range_error:
            row["error"] = " ".join(error for error in (override_error, range_error) if error)
        if not find:
            _append_row_error(row, "Enter a word or phrase in Find.")
            resolved.append(row)
            continue

        pattern = _phrase_pattern(find)
        matches = list(pattern.finditer(transcript))
        row_matches = []
        spans = None
        alignment = None
        if matches and word_times is not None:
            try:
                alignment = _alignment_data(pattern, word_times, len(matches))
                spans = alignment["spans"]
            except ValueError as exc:
                row["error"] = str(exc)
        elif matches:
            row["error"] = "Batch replacement requires GigaAM word timestamps from the ASR node."
        for match_index, match in enumerate(matches):
            if spans is None:
                start = end = 0.0
            else:
                start, end = spans[match_index]
            row_matches.append(
                {
                    "number": match_index + 1,
                    "start": float(start),
                    "end": float(end),
                    "context": _surrounding_text(transcript, match, tokens=tokens),
                }
            )
        row["matches"] = row_matches
        row["_matches"] = matches
        row["_spans"] = spans
        row["_alignment"] = alignment
        if not matches:
            row["error"] = f"No matches for “{find}”. Check the wording in Video Transcript."
            resolved.append(row)
            continue

        # A selected phrase may now be supplied literally through
        # phrase_overrides, or its current automatic phrase may be retained by
        # a range-only edit.  Empty Replace with is therefore valid until the
        # occurrence identities are known and we can verify each selection.
        if mode == MODE_REPLACE and not selection and len(matches) > 1:
            row["error"] = "Multiple matches found. Tick the matches to change or choose All matches."
        try:
            if mode == MODE_FIND:
                if not selection:
                    selected = (0,) if len(matches) == 1 else ()
                else:
                    selected, _ = _parse_selection(selection, len(matches), occurrence)
            elif mode == MODE_REPLACE and not selection and len(matches) > 1:
                selected = ()
            else:
                selected, _ = _parse_selection(selection, len(matches), occurrence)
        except ValueError as exc:
            selected = ()
            row["error"] = str(exc)
        row["_selected"] = selected
        resolved.append(row)
    _prepare_phrase_metadata(transcript, resolved, word_times, _normalize_edit_scope(edit_scope))
    for row in resolved:
        # ``_prepare_phrase_metadata`` enriches aligned matches with phrase
        # identity/ranges.  Preserve the effective selection flag even when a
        # malformed/legacy row could not produce that richer metadata.
        selected_indices = set(row.get("_selected", ()))
        for index, public_match in enumerate(row.get("matches") or ()):
            public_match.setdefault("selected", index in selected_indices)
        if row.get("error") or mode == MODE_FIND:
            continue
        overrides = row.get("_phrase_override_values") or {}
        matches = row.get("_matches") or ()
        infos = row.get("_phrase_infos") or ()
        for index in row.get("_selected", ()):
            if index >= len(matches) or index >= len(infos):
                continue
            key = infos[index].get("phrase_key")
            if (
                not str(row.get("replacement") or "").strip()
                and key not in overrides
                and key not in (row.get("_range_override_values") or {})
            ):
                row["error"] = "Enter Replace with or edit the selected phrase directly."
                break
    return resolved


def _selected_phrase_override(row, index):
    """Return the validated literal phrase for one selected occurrence."""
    infos = row.get("_phrase_infos") or ()
    if index >= len(infos):
        return None
    key = infos[index].get("phrase_key")
    value = (row.get("_phrase_override_values") or {}).get(key)
    return str(value).strip() if isinstance(value, str) and value.strip() else None


def _selected_range_override(row, index):
    """Return the shared validated interval for one selected occurrence."""
    infos = row.get("_phrase_infos") or ()
    if index >= len(infos):
        return None
    key = infos[index].get("phrase_key")
    value = (row.get("_range_override_values") or {}).get(key)
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        start, end = float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return None
    return (start, end) if isfinite(start) and isfinite(end) and start < end else None


def _preserve_outer_dialogue_quotes(source_text, replacement):
    """Carry source dialogue quotes around a literal phrase replacement."""
    source_text = str(source_text or "")
    replacement = str(replacement or "")
    opening = "\"“«„‹「『"
    closing = "\"”»‟›」』"
    leading = re.match(rf"^[{re.escape(opening)}]+", source_text)
    trailing = re.search(rf"[{re.escape(closing)}]+$", source_text)
    if leading and not replacement.startswith(tuple(opening)):
        replacement = leading.group() + replacement
    if trailing and not replacement.endswith(tuple(closing)):
        replacement = replacement + trailing.group()
    return replacement


def _compose_revised_transcript(transcript, rows):
    """Apply selected word replacements and literal phrase overrides safely."""
    edits = []
    manual_by_key = {}
    for row in rows:
        matches = row.get("_matches") or ()
        infos = row.get("_phrase_infos") or ()
        replacement = str(row.get("replacement") or "").strip()
        for index in row.get("_selected", ()):
            if index >= len(matches) or index >= len(infos):
                continue
            match = matches[index]
            info = infos[index]
            override = _selected_phrase_override(row, index)
            if override:
                key = info.get("phrase_key")
                current = manual_by_key.get(key)
                literal = _preserve_outer_dialogue_quotes(
                    transcript[
                        int(info.get("char_start", match.start())):
                        int(info.get("char_end", match.end()))
                    ],
                    override,
                )
                candidate = (
                    int(info.get("char_start", match.start())),
                    int(info.get("char_end", match.end())),
                    literal,
                    info,
                    override,
                )
                if current is not None and current[4] != override:
                    _append_row_error(
                        row,
                        f"Conflicting phrase overrides for segment {key!r}; no audio edit was planned.",
                    )
                else:
                    manual_by_key[key] = candidate
                continue
            if not replacement:
                # _batch_matches normally catches this; retain the guard for
                # callers that construct internal rows directly in tests.
                if not _selected_range_override(row, index):
                    _append_row_error(row, "Enter Replace with or edit the selected phrase directly.")
                continue
            edits.append((match.start(), match.end(), replacement, row, None))

    edits.extend(
        (candidate[0], candidate[1], candidate[2], None, candidate[3])
        for candidate in manual_by_key.values()
    )
    edits.sort(key=lambda item: (item[0], item[1]))
    for previous, current in zip(edits, edits[1:]):
        if current[0] < previous[1]:
            message = "Selected phrase edits overlap; choose one non-overlapping occurrence or segment."
            for row in (previous[3], current[3]):
                if row is not None:
                    _append_row_error(row, message)
    if any(row.get("error") for row in rows):
        return transcript, edits
    pieces = []
    cursor = 0
    for start, end, replacement, _row, _info in edits:
        if start < cursor:
            continue
        pieces.append(transcript[cursor:start])
        pieces.append(replacement)
        cursor = end
    pieces.append(transcript[cursor:])
    return "".join(pieces), edits


def _force_manual_phrase_plans(plan, specs, edit_scope):
    """Replace planner defaults with exact user phrase/range segments.

    The normal contextual planner remains responsible for automatic edits.  A
    manual phrase or time range, however, is an explicit contract: the bridge
    must render and verify exactly that literal text in exactly that interval
    and must not silently retry with a different context phrase.  Supplying a
    fifth context field marks this strictness for the bridge while preserving
    all legacy tuple shapes.
    """
    manual_specs = [
        spec for spec in specs
        if spec.get("phrase_override") or spec.get("range_override")
    ]
    if not manual_specs:
        return tuple(plan)
    forced = {}
    for spec in manual_specs:
        info = spec.get("phrase_info") or {}
        key = info.get("phrase_key")
        if not key or key in forced:
            continue
        info_phrase = str(info.get("phrase_text") or "").strip()
        source_phrase = ""
        try:
            source_phrase = spec.get("match").group()
        except (AttributeError, TypeError):
            source_phrase = ""
        phrase = str(
            spec.get("phrase_override")
            or info_phrase
            or spec.get("replacement")
            or source_phrase
            or ""
        ).strip()
        if not phrase:
            continue
        auto_start = float(info.get("auto_start", info.get("phrase_start", spec["span"][0])))
        auto_end = float(info.get("auto_end", info.get("phrase_end", spec["span"][1])))
        range_override = spec.get("range_override")
        if range_override is None:
            start, end = auto_start, auto_end
        else:
            start, end = float(range_override[0]), float(range_override[1])
            if edit_scope == EDIT_SCOPE_PAUSE:
                # Keep the planner safe when called directly (for example by
                # a legacy/plugin boundary that bypasses metadata enrichment):
                # a manual in-group hint still resolves to measured pause
                # edges before the strict bridge tuple is emitted.
                snapped = _pause_override_snap(info, start, end)
                if snapped is not None:
                    start, end = snapped
        expected = _spoken_phrase(phrase)
        if not expected:
            continue
        forced[key] = (
            start,
            end,
            phrase,
            expected,
            (start, end, phrase, expected, True),
            auto_start,
            auto_end,
        )

    used = set()
    result = []
    for item in plan:
        chosen_key = None
        try:
            item_start, item_end = _plan_interval(item)
        except (TypeError, ValueError, IndexError):
            item_start = item_end = 0.0
        for spec in manual_specs:
            info = spec.get("phrase_info") or {}
            key = info.get("phrase_key")
            if key in used or key not in forced:
                continue
            start, end = forced[key][:2]
            _auto_start, _auto_end = forced[key][5:7]
            if abs(float(_auto_start) - float(item_start)) < 1e-5 and abs(float(_auto_end) - float(item_end)) < 1e-5:
                chosen_key = key
                break
        if chosen_key is None:
            result.append(item)
            continue
        used.add(chosen_key)
        start, end, phrase, expected, context = forced[chosen_key][:5]
        if edit_scope == EDIT_SCOPE_PAUSE:
            result.append((start, end, phrase, expected, context, "pause"))
        else:
            result.append((start, end, phrase, expected, context))

    # If the automatic planner rejected a manual occurrence (usually because
    # its optional context touched another selected word), still expose its
    # exact narrow segment rather than falling back to another spoken phrase.
    for key, forced_item in forced.items():
        if key in used:
            continue
        start, end, phrase, expected, context = forced_item[:5]
        if edit_scope == EDIT_SCOPE_PAUSE:
            result.append((start, end, phrase, expected, context, "pause"))
        else:
            result.append((start, end, phrase, expected, context))
    return tuple(sorted(result, key=lambda item: (float(item[0]), float(item[1]), str(item[2]))))


def _mark_batch_overlaps(rows):
    """Mark source/timing collisions among selected, otherwise valid edits."""
    edits = []
    for row in rows:
        if row["error"] or row.get("_spans") is None:
            continue
        for index in row.get("_selected", ()):
            match = row["_matches"][index]
            infos = row.get("_phrase_infos") or ()
            if index < len(infos):
                info = infos[index]
                start = info.get("phrase_start", row["_spans"][index][0])
                end = info.get("phrase_end", row["_spans"][index][1])
            else:
                start, end = row["_spans"][index]
            key = infos[index].get("phrase_key") if index < len(infos) else None
            edits.append((match.start(), match.end(), float(start), float(end), row, key))
    edits.sort(key=lambda item: (item[0], item[1]))
    for index, previous in enumerate(edits):
        for current in edits[index + 1 :]:
            if (
                previous[5]
                and previous[5] == current[5]
                and _range_override_values_equal(previous[2:4], current[2:4])
            ):
                # Multiple rows can intentionally point at one pause/group
                # segment.  It is one bridge edit, not an overlap error.
                continue
            if current[0] < previous[1] and previous[0] < current[1]:
                message = "Selected source phrase matches overlap. Choose non-overlapping matches."
                previous[4]["error"] = message
                current[4]["error"] = message
            elif current[2] < previous[3] and previous[2] < current[3]:
                message = "Selected edit windows overlap in audio timing. Choose separate matches."
                previous[4]["error"] = message
                current[4]["error"] = message


def _batch_public_rows(rows):
    return [
        _batch_row(
            index=row["index"],
            find=row["find"],
            replacement=row["replacement"],
            selection=row["selection"],
            matches=row["matches"],
            error=row["error"],
            status=row.get("status", ""),
            phrase_overrides=row.get("phrase_overrides") or row.get("_phrase_overrides") or None,
            range_overrides=row.get("range_overrides") or row.get("_range_overrides") or None,
            stale_phrase_keys=row.get("stale_phrase_keys") or row.get("_stale_phrase_keys") or None,
            phrase_override_error=row.get("phrase_override_error") or row.get("_phrase_override_error") or None,
            range_override_error=row.get("range_override_error") or row.get("_range_override_error") or None,
        )
        for row in rows
    ]


def _execute_replacements_batch(
    transcript,
    rows_input,
    word_times,
    mode,
    occurrence,
    edit_scope=EDIT_SCOPE_WORD_CONTEXT,
    timeline=None,
):
    kind = "find" if mode == MODE_FIND else "replace"
    edit_scope = _normalize_edit_scope(edit_scope)
    if timeline is None:
        timeline = normalise_timeline(word_times)
    rows = _batch_matches(transcript, rows_input, word_times, mode, occurrence, edit_scope)
    if kind == "replace":
        _mark_batch_overlaps(rows)
    first_replacement = next((row["replacement"] for row in rows if row["replacement"]), "")
    preview_segments = edit_scope == EDIT_SCOPE_PAUSE and any(
        row.get("_selected")
        and (
            row.get("replacement")
            or any(
                (row.get("_phrase_override_values") or {}).get(
                    (row.get("_phrase_infos") or ())[index].get("phrase_key")
                )
                for index in row.get("_selected", ())
                if index < len(row.get("_phrase_infos") or ())
            )
        )
        for row in rows
    )
    if kind == "find" and not preview_segments:
        public_rows = _batch_public_rows(rows)
        ui = _batch_ui(public_rows, kind, timeline=timeline, edit_scope=edit_scope)
        return _show_without_edit(
            transcript,
            _batch_preview(rows, kind),
            first_replacement,
            ui=ui,
        )
    if not rows or any(row["error"] for row in rows):
        return _show_without_edit(
            transcript,
            _batch_preview(rows, kind),
            first_replacement,
            ui=_batch_ui(_batch_public_rows(rows), kind, timeline=timeline, edit_scope=edit_scope),
        )

    tokens = _token_spans(transcript)
    long_form = _is_long_transcript(transcript, word_times)
    edits = []
    reserved_matches = tuple(
        match.span()
        for row in rows
        for match in row.get("_matches", ())
    )
    for row in rows:
        for index in row["_selected"]:
            match = row["_matches"][index]
            start, end = row["_spans"][index]
            phrase_info = (row.get("_phrase_infos") or ())[index] if index < len(row.get("_phrase_infos") or ()) else None
            phrase_override = _selected_phrase_override(row, index)
            range_override = _selected_range_override(row, index)
            if (
                kind == "replace"
                and match.group().strip() == row["replacement"].strip()
                and not phrase_override
                and not range_override
            ):
                row.setdefault("_unchanged", []).append(index + 1)
                continue
            spec = {
                "match": match,
                "match_index": index,
                "span": (float(start), float(end)),
                "local_text": _local_target_transcript(
                    transcript,
                    row["_matches"],
                    index,
                    row["replacement"],
                    long_form,
                    tokens=tokens,
                ),
                "replacement": row["replacement"],
                "alignment": row.get("_alignment"),
                "phrase_info": phrase_info,
                "phrase_override": phrase_override,
                "range_override": range_override,
            }
            edits.append(
                (
                    match.start(),
                    match.end(),
                    float(start),
                    float(end),
                    spec["local_text"],
                    row["replacement"],
                    spec,
                )
            )
    revised, _source_edits = _compose_revised_transcript(transcript, rows)
    if any(row.get("error") for row in rows):
        return _show_without_edit(
            transcript,
            _batch_preview(rows, kind),
            first_replacement,
            ui=_batch_ui(_batch_public_rows(rows), kind, timeline=timeline, edit_scope=edit_scope),
        )
    timing_edits = sorted(edits, key=lambda item: (item[2], item[3], item[0], item[1]))
    specs = [item[6] for item in timing_edits]
    if edit_scope == EDIT_SCOPE_PAUSE:
        plan, statuses = _pause_edit_plans(
            transcript,
            specs,
            reserved_matches=reserved_matches,
        )
    else:
        plan = tuple(_contextual_edit_plans(
            transcript,
            specs,
            reserved_matches=reserved_matches,
        ))
        statuses = ()
    plan = _force_manual_phrase_plans(plan, specs, edit_scope)
    if statuses and edit_scope == EDIT_SCOPE_PAUSE:
        # The pause planner reports its automatic expected phrase before the
        # strict manual segment is forced.  Do not leave that stale success
        # badge next to the literal phrase the bridge will actually render;
        # retain fallback/error diagnostics for unrelated groups.
        manual_intervals = set()
        for spec in specs:
            if not (spec.get("phrase_override") or spec.get("range_override")):
                continue
            info = spec.get("phrase_info") or {}
            for start_key, end_key in (
                ("auto_start", "auto_end"),
                ("phrase_start", "phrase_end"),
            ):
                if info.get(start_key) is None or info.get(end_key) is None:
                    continue
                manual_intervals.add(
                    (round(float(info[start_key]), 3), round(float(info[end_key]), 3))
                )
        filtered_statuses = []
        for status in statuses:
            text = str(status)
            match = re.search(r"Pause to pause:\s*([0-9.]+)–([0-9.]+)\s*s", text)
            if match:
                interval = (round(float(match.group(1)), 3), round(float(match.group(2)), 3))
                if interval in manual_intervals:
                    continue
            filtered_statuses.append(status)
        statuses = tuple(filtered_statuses)
    # Surface exact grouped phrases and fallback reasons in both the row
    # badges and the PreviewAny status text.  A grouped pause plan can cover
    # several selected rows; annotate each matching occurrence with the same
    # measured segment.
    if edit_scope == EDIT_SCOPE_PAUSE:
        for row in rows:
            row_statuses = []
            for item in plan:
                if len(item) < 4:
                    continue
                try:
                    item_start, item_end, _item_prompt, expected = item[:4]
                except (TypeError, ValueError):
                    continue
                for match_number, match in enumerate(row.get("_matches", ()), start=1):
                    if match_number - 1 not in row.get("_selected", ()):
                        continue
                    span = row.get("_spans") or ()
                    if match_number - 1 >= len(span):
                        continue
                    target_start = float(span[match_number - 1][0])
                    if float(item_start) <= target_start <= float(item_end):
                        detail = f"segment {float(item_start):.3f}–{float(item_end):.3f} s: {expected}"
                        if detail not in row_statuses:
                            row_statuses.append(detail)
                        for public_match in row.get("matches", ()):
                            if public_match.get("number") == match_number:
                                public_match["context"] = (
                                    f"{public_match.get('context', '')} · {detail}"
                                )
            # The exact segment is already repeated in each selected Match
            # entry.  Keep the aggregate planner status once (on the first
            # row) so the Replace status is useful without duplicate lines.
            if statuses:
                row["status"] = "; ".join(statuses) if row is rows[0] else ""
            else:
                row["status"] = "; ".join(row_statuses)
    for row in rows:
        if row.get("_unchanged"):
            numbers = ", ".join(map(str, row["_unchanged"]))
            detail = f"Unchanged text at match {numbers}; no separate audio edit."
            row["status"] = " ".join(filter(None, (row.get("status"), detail)))
    public_rows = _batch_public_rows(rows)
    ui = _batch_ui(public_rows, kind, timeline=timeline, edit_scope=edit_scope)
    if not plan or kind == "find":
        return _show_without_edit(
            transcript,
            _batch_preview(rows, kind),
            first_replacement,
            ui=ui,
        )
    preview = _batch_preview(rows, kind, revised=revised)
    first_start, first_end = plan[0][0], plan[0][1]
    return io.NodeOutput(
        revised,
        first_start,
        first_end,
        preview,
        plan[0][3],
        tuple(plan),
        ui=ui,
    )


class Drama3ReplaceTranscriptWord(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="Drama3ReplaceTranscriptWord",
            display_name="Drama 3 · Replace word in transcript",
            category="T8/Drama3/Bridge",
            inputs=[
                io.String.Input("transcript", multiline=True, force_input=True),
                io.String.Input("original_word", default="", display_name="Find"),
                io.String.Input("replacement_word", default="", display_name="Replace with"),
                io.Combo.Input("occurrence", options=["last", "first"], default="last"),
                WordTimes.Input("word_times", optional=True),
                io.String.Input(
                    "selection",
                    default="",
                    optional=True,
                    display_name="Match numbers",
                    tooltip="Enter 2, 1,3-5, or all. Leave blank for a single match.",
                ),
                io.Combo.Input(
                    "mode",
                    options=[MODE_AUTO, MODE_TRANSCRIBE, MODE_FIND, MODE_REPLACE],
                    default=MODE_AUTO,
                    display_name="Action",
                    optional=True,
                ),
                io.String.Input(
                    "replacements_json",
                    default="",
                    optional=True,
                    display_name="Batch replacements (JSON)",
                ),
                io.Combo.Input(
                    "edit_scope",
                    options=[EDIT_SCOPE_WORD_CONTEXT, EDIT_SCOPE_PAUSE],
                    default=EDIT_SCOPE_WORD_CONTEXT,
                    optional=True,
                    display_name="Edit scope",
                ),
            ],
            outputs=[
                io.String.Output(display_name="revised transcript"),
                io.Float.Output(display_name="start (s)"),
                io.Float.Output(display_name="end (s)"),
                io.String.Output(display_name="edit preview"),
                io.String.Output(display_name="replacement phrase"),
                WordEditPlan.Output(display_name="word edit plan"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, mode=MODE_AUTO, **kwargs):
        # Match badges need a fresh UI event, even for an unchanged search.
        return float("nan") if mode == MODE_FIND else False

    @classmethod
    def execute(
        cls,
        transcript,
        original_word,
        replacement_word,
        occurrence,
        word_times=None,
        selection="",
        mode=MODE_AUTO,
        replacements_json="",
        edit_scope=EDIT_SCOPE_WORD_CONTEXT,
    ):
        transcript = str(transcript or "")
        original_word = str(original_word or "").strip()
        replacement_word = str(replacement_word or "").strip()
        selection_text = str(selection or "").strip()
        edit_scope = _normalize_edit_scope(edit_scope)
        timeline = normalise_timeline(word_times)
        if mode == MODE_TRANSCRIBE:
            message = (
                "Transcript ready. Copy the word or phrase from Video Transcript into Find."
                if transcript.strip()
                else "No speech was recognized in the audio track."
            )
            return _show_without_edit(
                transcript,
                message,
                replacement_word,
                ui=_batch_ui([], "transcribe", timeline=timeline, edit_scope=edit_scope),
            )

        batch_text = str(replacements_json or "").strip()
        if batch_text:
            kind = "find" if mode == MODE_FIND else "replace"
            try:
                payload = json.loads(batch_text)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                row = _batch_row(1, error=f"Invalid replacements JSON: {exc}")
                return _show_without_edit(
                    transcript,
                    _batch_preview([row], kind),
                    replacement_word,
                    ui=_batch_ui([row], kind, timeline=timeline, edit_scope=edit_scope),
                )
            if not isinstance(payload, list):
                row = _batch_row(1, error="replacements_json must be a JSON array of replacement rows.")
                return _show_without_edit(
                    transcript,
                    _batch_preview([row], kind),
                    replacement_word,
                    ui=_batch_ui([row], kind, timeline=timeline, edit_scope=edit_scope),
                )
            return _execute_replacements_batch(
                transcript,
                payload,
                word_times,
                mode,
                occurrence,
                edit_scope,
                timeline,
            )
        preview_requested = mode == MODE_FIND or selection_text.casefold() in {"preview", "список"}
        if not original_word:
            if mode != MODE_AUTO:
                return _show_without_edit(
                    transcript,
                    "Enter a word or phrase from Video Transcript in Find.",
                    replacement_word,
                    ui=_batch_ui([], "find" if mode == MODE_FIND else "replace", timeline=timeline, edit_scope=edit_scope),
                )
            raise ValueError("Enter the original word and its replacement")
        if not replacement_word and not preview_requested:
            if mode == MODE_REPLACE:
                return _show_without_edit(
                    transcript,
                    "Enter a word or phrase in Replace with.",
                    replacement_word,
                    ui=_batch_ui([], "replace", timeline=timeline, edit_scope=edit_scope),
                )
            raise ValueError("Enter the original word and its replacement")
        pattern = _phrase_pattern(original_word)
        matches = list(pattern.finditer(transcript))
        if not matches:
            if preview_requested or mode == MODE_REPLACE:
                message = f"No matches for “{original_word}”. Check the wording in Video Transcript."
                return _show_without_edit(
                    transcript,
                    message,
                    replacement_word,
                    ui=_batch_ui([], "find" if preview_requested else "replace", timeline=timeline, edit_scope=edit_scope),
                )
            raise ValueError(f"The transcript does not contain {original_word!r}")
        choose_occurrences = mode == MODE_REPLACE and len(matches) > 1 and not selection_text
        selected, preview_mode = _parse_selection(
            "список" if preview_requested or choose_occurrences else selection_text, len(matches), occurrence
        )

        # Preserve the old no-word-times graph exactly for its default (empty)
        # selection.  Explicit selection modes need acoustic alignment to make
        # a safe plan, so fail early with a useful message instead of silently
        # sending a potentially wrong interval to Drama 3.
        if word_times is None:
            if selection_text or preview_mode:
                raise ValueError("selection requires GigaAM word timestamps from the ASR node")
            index = selected[0]
            match = matches[index]
            revised = transcript[:match.start()] + replacement_word + transcript[match.end():]
            preview = revised
            if edit_scope == EDIT_SCOPE_PAUSE:
                preview = (
                    f"{revised}\n\nStatus: Pause to pause fallback: "
                    "GigaAM word timestamps are unavailable; using Word context."
                )
            return io.NodeOutput(
                revised,
                0.0,
                0.0,
                preview,
                replacement_word,
                (),
                ui=_batch_ui([], "replace", timeline=timeline, edit_scope=edit_scope),
            )

        alignment = _alignment_data(pattern, word_times, len(matches))
        spans = alignment["spans"]
        if preview_mode:
            preview = _preview_text(transcript, matches, spans, (), tokens=_token_spans(transcript))
            if choose_occurrences:
                preview = "Multiple matches found. Enter Match numbers or all, then click Replace.\n\n" + preview
            return _show_without_edit(
                transcript,
                preview,
                replacement_word,
                ui=_batch_ui([], "find" if preview_requested else "replace", timeline=timeline, edit_scope=edit_scope),
            )

        revised_parts = []
        cursor = 0
        selected_set = set(selected)
        for index, match in enumerate(matches):
            if index in selected_set:
                revised_parts.append(transcript[cursor:match.start()])
                revised_parts.append(replacement_word)
                cursor = match.end()
        revised_parts.append(transcript[cursor:])
        revised = "".join(revised_parts)

        # Keep the existing scalar sockets meaningful for old graphs: they
        # represent the first selected occurrence.  The appended plan carries
        # every selected edit to the multi-edit bridge.
        first_index = selected[0]
        start, end = spans[first_index]
        long_form = _is_long_transcript(transcript, word_times)
        tokens = _token_spans(transcript)
        specs = [
            {
                "match": matches[index],
                "match_index": index,
                "span": (float(spans[index][0]), float(spans[index][1])),
                "local_text": _local_target_transcript(
                    transcript, matches, index, replacement_word, long_form, tokens=tokens
                ),
                "replacement": replacement_word,
                "alignment": alignment,
            }
            for index in selected
        ]
        statuses = ()
        if edit_scope == EDIT_SCOPE_PAUSE:
            plan, statuses = _pause_edit_plans(
                transcript,
                specs,
                reserved_matches=tuple(match.span() for match in matches),
            )
        else:
            plan = tuple(
                _contextual_edit_plans(
                    transcript,
                    specs,
                    reserved_matches=tuple(match.span() for match in matches),
                )
            )
        preview = _preview_text(
            transcript,
            matches,
            spans,
            selected,
            tokens=tokens,
            pause_plan=plan if edit_scope == EDIT_SCOPE_PAUSE else (),
            statuses=statuses,
        )
        if not long_form:
            preview = f"{preview}\n\n{revised}"
        if edit_scope == EDIT_SCOPE_PAUSE and plan:
            start, end = float(plan[0][0]), float(plan[0][1])
            phrase_output = plan[0][3]
        else:
            phrase_output = replacement_word
        return io.NodeOutput(
            revised,
            start,
            end,
            preview,
            phrase_output,
            plan,
            ui=_batch_ui([], "replace", timeline=timeline, edit_scope=edit_scope),
        )
