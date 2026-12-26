"""Audio optimizer for long videos without subtitles: Groq Whisper Turbo API + ffmpeg silence-trim & chunking."""

from __future__ import annotations

import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx


GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"


@dataclass
class GroqTranscriptResult:
    cues: List[Dict[str, Any]]
    language: str
    is_vietnamese: bool
    duration_sec: float


@dataclass
class AudioChunk:
    path: Path
    orig_start_sec: float
    orig_end_sec: float
    mime_type: str = "audio/mp4"
    compressed: bool = False


def find_ffmpeg_bin(binary: str = "ffmpeg") -> Optional[str]:
    """Locate ffmpeg or ffprobe in PATH or WinGet packages folder."""
    found = shutil.which(binary)
    if found:
        return found
    local_app = os.getenv("LOCALAPPDATA")
    if local_app:
        winget_dir = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_dir.exists():
            for p in winget_dir.glob(f"*FFmpeg*/**/bin/{binary}.exe"):
                return str(p)
    return None


def probe_audio_duration(audio_path: Path) -> float:
    """Return audio duration in seconds via ffprobe (0.0 if probe unavailable)."""
    ffprobe = find_ffmpeg_bin("ffprobe")
    if not ffprobe or not audio_path.exists():
        return 0.0
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return max(0.0, float(proc.stdout.strip()))
    except Exception:
        pass
    return 0.0


def _run_ffmpeg(args: List[str], timeout: int = 180) -> bool:
    ffmpeg = find_ffmpeg_bin("ffmpeg")
    if not ffmpeg:
        return False
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _is_vi_language(lang: str) -> bool:
    low = (lang or "").strip().lower()
    return low in {"vi", "vie", "vietnamese"} or low.startswith("vi-") or low.startswith("vi_")


def transcribe_audio_with_groq(
    audio_path: Path,
    api_key: str,
    model: str = "whisper-large-v3-turbo",
    language_hint: Optional[str] = None,
    work_dir: Optional[Path] = None,
) -> Optional[GroqTranscriptResult]:
    """Transcribe any audio fast via Groq Whisper API (~200x realtime, cuts Gemini tokens by ~90%)."""
    if not api_key or not audio_path.exists():
        return None

    tmp_dir = (work_dir or audio_path.parent) / "_groq_asr"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Skip ffmpeg re-encoding if input is already a compact audio-only file under 18 MB and 25 min!
    orig_dur = probe_audio_duration(audio_path)
    orig_size_mb = audio_path.stat().st_size / (1024 * 1024)
    is_direct_audio = audio_path.suffix.lower() in {".mp3", ".m4a", ".ogg", ".opus"}
    if is_direct_audio and orig_size_mb <= 18.0 and (orig_dur <= 1500.0):
        target_audio = audio_path
    else:
        # Compress to mono 16kHz 32kbps MP3 (~0.24 MB/minute -> 60 min is only ~14 MB!)
        compact_mp3 = tmp_dir / "compact_16k.mp3"
        ok = _run_ffmpeg(["-i", str(audio_path), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", str(compact_mp3)])
        target_audio = compact_mp3 if (ok and compact_mp3.exists() and compact_mp3.stat().st_size > 1024) else audio_path
        orig_dur = probe_audio_duration(target_audio)

    size_mb = target_audio.stat().st_size / (1024 * 1024)

    # Split into 20-minute chunks only if > 25 min or > 21 MB (Groq limit is 25 MB)
    chunk_entries: List[tuple[Path, float]] = []
    if orig_dur > 1500.0 or size_mb > 21.0:
        seg_sec = 1200  # 20 minutes per chunk
        pattern = tmp_dir / "groq_part_%03d.mp3"
        split_ok = _run_ffmpeg(
            [
                "-i",
                str(target_audio),
                "-f",
                "segment",
                "-segment_time",
                str(seg_sec),
                "-c",
                "copy",
                str(pattern),
            ]
        )
        parts = sorted(tmp_dir.glob("groq_part_*.mp3")) if split_ok else []
        if parts:
            offset = 0.0
            for part in parts:
                chunk_entries.append((part, offset))
                part_dur = probe_audio_duration(part)
                offset += part_dur if part_dur > 0 else float(seg_sec)

    if not chunk_entries:
        chunk_entries = [(target_audio, 0.0)]

    def _call_groq_chunk(item: tuple[Path, float]) -> tuple[List[Dict[str, Any]], str]:
        part_path, offset_sec = item
        mime = "audio/mpeg" if part_path.suffix.lower() == ".mp3" else "audio/mp4"
        data_fields: Dict[str, Any] = {
            "model": model,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if language_hint:
            data_fields["language"] = language_hint

        headers = {"Authorization": f"Bearer {api_key}"}
        with httpx.Client(timeout=180.0) as client:
            with part_path.open("rb") as fh:
                resp = client.post(
                    GROQ_TRANSCRIPTION_URL,
                    headers=headers,
                    data=data_fields,
                    files={"file": (part_path.name, fh, mime)},
                )
        if resp.status_code != 200:
            raise RuntimeError(f"Groq Whisper HTTP {resp.status_code}: {resp.text[:220]}")
        payload = resp.json()
        lang = str(payload.get("language") or language_hint or "").strip()
        segments = payload.get("segments") or []
        cues: List[Dict[str, Any]] = []
        for seg in segments:
            txt = str(seg.get("text") or "").strip()
            if not txt:
                continue
            start = float(seg.get("start") or 0.0) + offset_sec
            end = float(seg.get("end") or start) + offset_sec
            cues.append({"start": start, "end": end, "text": txt})
        if not cues and payload.get("text"):
            cues.append({"start": offset_sec, "end": offset_sec + max(1.0, orig_dur), "text": str(payload["text"]).strip()})
        return cues, lang

    try:
        if len(chunk_entries) == 1:
            cues, detected_lang = _call_groq_chunk(chunk_entries[0])
        else:
            print(f"      -> Groq Whisper chia {len(chunk_entries)} đoạn song song ({size_mb:.1f} MB)...")
            with ThreadPoolExecutor(max_workers=min(3, len(chunk_entries))) as pool:
                results = list(pool.map(_call_groq_chunk, chunk_entries))
            cues = []
            detected_lang = ""
            for part_cues, part_lang in results:
                cues.extend(part_cues)
                if not detected_lang and part_lang:
                    detected_lang = part_lang
        if not cues:
            return None
        cues.sort(key=lambda x: x["start"])
        return GroqTranscriptResult(
            cues=cues,
            language=detected_lang or "unknown",
            is_vietnamese=_is_vi_language(detected_lang),
            duration_sec=orig_dur,
        )
    except Exception as exc:
        print(f"      -> Groq Whisper tạm lỗi ({exc}) -> tự động chuyển sang Gemini Audio nén ffmpeg...")
        return None


def prepare_audio_chunks_for_gemini(
    audio_path: Path,
    work_dir: Optional[Path] = None,
    max_orig_chunk_sec: float = 660.0,
) -> List[AudioChunk]:
    """Optimize audio for Gemini Audio: trim silences + 1.25x speed (~35-45% fewer tokens) & split long audio."""
    orig_dur = probe_audio_duration(audio_path)
    tmp_dir = (work_dir or audio_path.parent) / "_gemini_audio_opt"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Short audio (< 60s): skip heavy processing if small enough
    if 0 < orig_dur < 60.0 and audio_path.stat().st_size < 4 * 1024 * 1024:
        return [AudioChunk(path=audio_path, orig_start_sec=0.0, orig_end_sec=orig_dur, compressed=False)]

    # Split original audio cleanly first if > 12 minutes so each chunk keeps exact original time anchors
    raw_segments: List[tuple[Path, float, float]] = []
    if orig_dur > 720.0:
        seg_sec = int(max_orig_chunk_sec)
        pattern = tmp_dir / "raw_part_%03d.m4a"
        split_ok = _run_ffmpeg(
            [
                "-i",
                str(audio_path),
                "-vn",
                "-f",
                "segment",
                "-segment_time",
                str(seg_sec),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "32k",
                str(pattern),
            ]
        )
        parts = sorted(tmp_dir.glob("raw_part_*.m4a")) if split_ok else []
        if parts:
            offset = 0.0
            for part in parts:
                pdur = probe_audio_duration(part) or float(seg_sec)
                raw_segments.append((part, offset, offset + pdur))
                offset += pdur

    if not raw_segments:
        raw_segments = [(audio_path, 0.0, orig_dur)]

    # Compress each chunk: trim dead silence (>0.45s below -38dB) + mild 1.25x speed -> cuts Gemini audio tokens ~35-45%
    optimized: List[AudioChunk] = []
    af_filter = "silenceremove=stop_periods=-1:stop_duration=0.45:stop_threshold=-38dB,atempo=1.25"

    for idx, (seg_path, start_s, end_s) in enumerate(raw_segments):
        out_m4a = tmp_dir / f"opt_part_{idx:03d}.m4a"
        ok = _run_ffmpeg(
            [
                "-i",
                str(seg_path),
                "-vn",
                "-af",
                af_filter,
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "32k",
                str(out_m4a),
            ]
        )
        if ok and out_m4a.exists() and out_m4a.stat().st_size > 1024:
            opt_dur = probe_audio_duration(out_m4a)
            orig_seg_dur = max(1.0, end_s - start_s)
            # Safety check: if silence filter stripped too aggressively (< 35% of original), retry with atempo=1.25 only
            if opt_dur > 0 and opt_dur < orig_seg_dur * 0.35:
                ok2 = _run_ffmpeg(
                    [
                        "-i",
                        str(seg_path),
                        "-vn",
                        "-af",
                        "atempo=1.25",
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-b:a",
                        "32k",
                        str(out_m4a),
                    ]
                )
                if ok2 and out_m4a.exists() and out_m4a.stat().st_size > 1024:
                    optimized.append(AudioChunk(path=out_m4a, orig_start_sec=start_s, orig_end_sec=end_s, compressed=True))
                    continue
            optimized.append(AudioChunk(path=out_m4a, orig_start_sec=start_s, orig_end_sec=end_s, compressed=True))
        else:
            optimized.append(AudioChunk(path=seg_path, orig_start_sec=start_s, orig_end_sec=end_s, compressed=False))

    return optimized
