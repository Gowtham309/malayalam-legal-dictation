"""Windows PortAudio filtering, clutter exclusion, global idle re-init, and 16 kHz probing."""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from src.domain.constants import AUDIO_SAMPLE_RATE_HZ

if TYPE_CHECKING:
    from src.audio._backend import SoundDeviceBackend

_LOGGER = logging.getLogger(__name__)
_MME_TRUNCATED_NAME_LEN = 31
_VIRTUAL_EXACT_NAMES = frozenset(
    {
        "microsoft sound mapper - input",
        "microsoft sound mapper - output",
        "primary sound capture driver",
        "primary sound driver",
    }
)


@dataclass(frozen=True, slots=True)
class CandidateContext:
    """Shared host-API and 16 kHz probe cache for ranking duplicate input devices."""

    api_names: dict[int, str]
    default_hostapi: int | None
    probe_cache: dict[int, bool]


def normalize_device_name(device_name: str | None) -> str | None:
    """Normalize a microphone device name to NFC and convert blank strings to None."""
    if device_name is None:
        return None
    cleaned = unicodedata.normalize("NFC", device_name).strip()
    return cleaned or None


def extract_device_name(info: object) -> str | None:
    """Extract normalized input device name if info describes an input-capable PortAudio device."""
    if not isinstance(info, dict):
        return None
    raw_name, channels = info.get("name"), info.get("max_input_channels", 0)
    cleaned = normalize_device_name(raw_name) if isinstance(raw_name, str) else None
    if cleaned is None or channels is None or isinstance(channels, bool):
        return None
    try:
        return cleaned if int(channels) > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _int_field(info: object, key: str) -> int | None:
    val = info.get(key) if isinstance(info, dict) else None
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def device_index_of(info: object, fallback_index: int) -> int:
    """Return integer device index from a PortAudio device dict, or fallback_index."""
    idx = _int_field(info, "index")
    return fallback_index if idx is None else idx


def hostapi_of(info: object) -> int | None:
    """Return integer hostapi index from a PortAudio device dict, guarding bool/invalid types."""
    return _int_field(info, "hostapi")


def query_hostapis(sd_backend: SoundDeviceBackend) -> list[dict[str, Any]]:
    """Return raw host-API dicts when query_hostapis() is supported by backend."""
    fetcher = getattr(sd_backend, "query_hostapis", None)
    if not callable(fetcher):
        return []
    try:
        apis = fetcher()
    except Exception as exc:
        _LOGGER.warning("event=query_hostapis_failed error_type=%s", type(exc).__name__)
        return []
    return [api for api in apis if isinstance(api, dict)] if hasattr(apis, "__iter__") else []


def hostapi_names_from(hostapis: list[dict[str, Any]]) -> dict[int, str]:
    """Build lowercase host-API name mapping keyed by host-API index."""
    return {
        idx: raw.strip().lower()
        for idx, api in enumerate(hostapis)
        if isinstance(raw := api.get("name"), str)
    }


def excluded_listing_hostapis(api_names: dict[int, str]) -> set[int]:
    """Return host-API indices whose devices should be omitted from the mic dropdown."""
    has_directsound = any("directsound" in name for name in api_names.values())
    return {
        idx
        for idx, name in api_names.items()
        if "wdm-ks" in name or (has_directsound and name == "mme")
    }


def is_clutter_device_name(name: str) -> bool:
    """Return True for Windows sound mappers, Stereo Mix loopbacks, and empty WDM-KS pins."""
    lowered = name.casefold()
    return (
        lowered in _VIRTUAL_EXACT_NAMES
        or lowered.startswith(("microsoft sound mapper", "stereo mix"))
        or lowered.endswith("()")
    )


def refresh_audio_devices(sd_backend: SoundDeviceBackend) -> None:
    """Re-initialize PortAudio globally when idle so newly connected OS microphones become visible.

    Because PortAudio's _terminate()/_initialize() cycle resets process-wide audio state,
    callers must hold the audio lifecycle lock and invoke this only while no stream is active.
    """
    terminate = getattr(sd_backend, "_terminate", None)
    initialize = getattr(sd_backend, "_initialize", None)
    if not (callable(terminate) and callable(initialize)):
        return
    for phase, hook in (("terminate", terminate), ("initialize", initialize)):
        try:
            hook()
        except Exception as exc:
            _LOGGER.warning(
                "event=audio_device_refresh_failed phase=%s error_type=%s",
                phase,
                type(exc).__name__,
            )


def supports_16khz_mono(
    sd_backend: SoundDeviceBackend, device_index: int, cache: dict[int, bool] | None = None
) -> bool:
    """Return True if backend accepts 16 kHz mono float32 input on device_index."""
    if cache is not None and device_index in cache:
        return cache[device_index]
    checker = getattr(sd_backend, "check_input_settings", None)
    supported = True
    if callable(checker):
        try:
            checker(
                device=device_index, channels=1, dtype="float32", samplerate=AUDIO_SAMPLE_RATE_HZ
            )
        except Exception as exc:
            _LOGGER.debug(
                "event=probe_16khz_rejected device_index=%d error_type=%s",
                device_index,
                type(exc).__name__,
            )
            supported = False
    if cache is not None:
        cache[device_index] = supported
    return supported


def hostapi_rank(dev: object, api_names: dict[int, str]) -> int:
    """Rank Windows host APIs for 16 kHz reliability: DirectSound < WASAPI < MME < WDM-KS."""
    if not api_names:
        return 0
    raw_hostapi = hostapi_of(dev)
    if raw_hostapi is None:
        return 2
    api_name = api_names.get(raw_hostapi, "")
    for tier, token in enumerate(("directsound", "wasapi")):
        if token in api_name:
            return tier
    return 3 if "wdm-ks" in api_name else 2


def _candidate_sort_key(
    sd_backend: SoundDeviceBackend,
    ctx: CandidateContext,
    item: tuple[int, tuple[int, str, object]],
) -> tuple[int, int, int, int]:
    pos, (resolved_idx, _name, dev) = item
    ok_16k = 0 if supports_16khz_mono(sd_backend, resolved_idx, ctx.probe_cache) else 1
    api_tier = hostapi_rank(dev, ctx.api_names)
    is_default = ctx.default_hostapi is not None and hostapi_of(dev) == ctx.default_hostapi
    return (ok_16k, api_tier, 0 if is_default else 1, pos)


def pick_best_candidate(
    sd_backend: SoundDeviceBackend,
    matches: list[tuple[int, str, object]],
    ctx: CandidateContext,
) -> tuple[int, str]:
    """Select the highest-priority input candidate (16 kHz-capable DirectSound preferred)."""
    if len(matches) == 1:
        return matches[0][0], matches[0][1]
    _, (resolved_idx, name, _) = min(
        enumerate(matches),
        key=lambda item: _candidate_sort_key(sd_backend, ctx, item),
    )
    return resolved_idx, name


def collect_exact_matches(devices: object, target_name: str) -> list[tuple[int, str, object]]:
    """Collect input devices matching normalized target_name exactly."""
    if not hasattr(devices, "__iter__"):
        return []
    return [
        (device_index_of(dev, idx), name, dev)
        for idx, dev in enumerate(devices)
        if (name := extract_device_name(dev)) is not None and name == target_name
    ]


def _is_modern_win_api(dev: object, api_names: dict[int, str]) -> bool:
    hostapi = hostapi_of(dev)
    api_name = api_names.get(hostapi, "") if hostapi is not None else ""
    return "directsound" in api_name or "wasapi" in api_name


def _mme_31char_prefix(info: object) -> str | None:
    raw = info.get("name") if isinstance(info, dict) else None
    if not isinstance(raw, str):
        return None
    prefix = unicodedata.normalize("NFC", raw)
    return prefix if len(prefix) == _MME_TRUNCATED_NAME_LEN else None


def _collect_prefix_matches(
    devices: list[object], info: object, api_names: dict[int, str]
) -> list[tuple[int, str, object]]:
    raw_prefix = _mme_31char_prefix(info)
    if raw_prefix is None:
        return []
    matches: list[tuple[int, str, object]] = []
    distinct_names: set[str] = set()
    for idx, dev in enumerate(devices):
        if not _is_modern_win_api(dev, api_names):
            continue
        name = extract_device_name(dev)
        if name is not None and name.startswith(raw_prefix):
            distinct_names.add(name)
            matches.append((device_index_of(dev, idx), name, dev))
    return matches if len(distinct_names) == 1 else []


def _directsound_default_index(hostapis: list[dict[str, Any]]) -> int | None:
    for api in hostapis:
        raw_name = api.get("name")
        if isinstance(raw_name, str) and "directsound" in raw_name.strip().lower():
            ds_idx = api.get("default_input_device")
            if isinstance(ds_idx, int) and not isinstance(ds_idx, bool) and ds_idx >= 0:
                return ds_idx
    return None


def _directsound_default_candidate(
    sd_backend: SoundDeviceBackend,
    hostapis: list[dict[str, Any]],
    devices: list[object],
    probe_cache: dict[int, bool],
) -> tuple[int, str] | None:
    ds_idx = _directsound_default_index(hostapis)
    if ds_idx is None:
        return None
    for idx, dev in enumerate(devices):
        if device_index_of(dev, idx) == ds_idx:
            ds_name = extract_device_name(dev)
            if ds_name is not None and supports_16khz_mono(sd_backend, ds_idx, probe_cache):
                return ds_idx, ds_name
            return None
    return None


def resolve_default_fallback(
    sd_backend: SoundDeviceBackend, info: object, probe_cache: dict[int, bool]
) -> tuple[int, str] | None:
    """Resolve a 16 kHz-capable DirectSound/WASAPI fallback when OS default rejects 16 kHz."""
    default_name = extract_device_name(info)
    raw_devices = sd_backend.query_devices()
    if default_name is None or not hasattr(raw_devices, "__iter__"):
        return None
    devices = list(raw_devices)
    hostapis = query_hostapis(sd_backend)
    ctx = CandidateContext(
        api_names=hostapi_names_from(hostapis),
        default_hostapi=hostapi_of(info),
        probe_cache=probe_cache,
    )
    for matches in (
        collect_exact_matches(devices, default_name),
        _collect_prefix_matches(devices, info, ctx.api_names),
    ):
        if matches:
            idx, name = pick_best_candidate(sd_backend, matches, ctx)
            if supports_16khz_mono(sd_backend, idx, probe_cache):
                return idx, name
    return _directsound_default_candidate(sd_backend, hostapis, devices, probe_cache)
