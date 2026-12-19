"""Chroma-based audio synchronization and FFmpeg mixing utility.

Automatically finds the time offset between a reference track (e.g., instrumental/MR)
and a target track (e.g., vocal recording) using 12-bin chroma cross-correlation,
then mixes both tracks into a single stereo AAC (.m4a) file with balanced levels
and peak limiting.
"""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile


def decode_to_mono_wav(input_path: str, output_wav: str, sample_rate: int = 16000) -> None:
    """Decode an audio file to mono 16-bit PCM WAV using ffmpeg."""
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", input_path,
        "-ac", "1", "-ar", str(sample_rate),
        output_wav,
    ]
    subprocess.run(cmd, check=True)


def compute_chroma(
    y: np.ndarray,
    sr: int,
    n_fft: int = 4096,
    hop: int = 320,
    fmin: float = 100.0,
    fmax: float = 1500.0,
) -> tuple[np.ndarray, float]:
    """Compute L2-normalized 12-bin log-chroma features from mono audio."""
    freqs, _, zxx = signal.stft(y, fs=sr, nperseg=n_fft, noverlap=n_fft - hop)
    mag = np.abs(zxx) ** 2
    valid = (freqs >= fmin) & (freqs <= fmax)
    f_valid = freqs[valid]
    mag_valid = mag[valid, :]

    midi = 69.0 + 12.0 * np.log2(f_valid / 440.0)
    bins = np.round(midi).astype(int) % 12

    chroma = np.zeros((12, mag_valid.shape[1]), dtype=np.float64)
    for b in range(12):
        chroma[b] = np.sum(mag_valid[bins == b], axis=0)

    chroma = np.log1p(chroma * 1e4)
    norms = np.sqrt(np.sum(chroma ** 2, axis=0, keepdims=True)) + 1e-8
    chroma = chroma / norms
    chroma = chroma - np.mean(chroma, axis=1, keepdims=True)
    return chroma, hop / sr


def estimate_offset_seconds(
    ref_wav: str,
    target_wav: str,
    min_lag: float = -30.0,
    max_lag: float = 30.0,
    rms_threshold: float = 0.02,
) -> float:
    """Estimate lag (seconds) where target starts relative to reference.

    A positive lag means `target` starts `lag` seconds after `ref` starts.
    """
    sr1, y1_raw = wavfile.read(ref_wav)
    sr2, y2_raw = wavfile.read(target_wav)
    if sr1 != sr2:
        raise ValueError(f"Sample rate mismatch: {sr1} vs {sr2}")

    y1 = y1_raw.astype(np.float64) / 32768.0
    y2 = y2_raw.astype(np.float64) / 32768.0

    hop = 320
    c1, dt = compute_chroma(y1, sr1, hop=hop)
    c2, _ = compute_chroma(y2, sr2, hop=hop)

    # Focus on active (non-silent) frames of the target track
    rms2 = np.array([
        np.sqrt(np.mean(y2[i * hop : i * hop + 4096] ** 2))
        for i in range(c2.shape[1])
    ])
    active_idx = np.where(rms2 > rms_threshold)[0]
    if len(active_idx) == 0:
        active_idx = np.arange(c2.shape[1])

    best_score = -np.inf
    best_lag = 0.0
    for lag_sec in np.arange(min_lag, max_lag + 1e-6, 0.02):
        lag_frames = int(round(lag_sec / dt))
        idx1 = active_idx + lag_frames
        valid = (idx1 >= 0) & (idx1 < c1.shape[1])
        if np.sum(valid) < 50:
            continue
        score = float(np.mean(np.sum(c1[:, idx1[valid]] * c2[:, active_idx[valid]], axis=0)))
        if score > best_score:
            best_score = score
            best_lag = float(lag_sec)

    return round(best_lag, 3)


def mix_audio_tracks(
    ref_path: str,
    target_path: str,
    output_path: str,
    offset_sec: float,
    ref_volume: float = 0.45,
    target_volume: float = 0.95,
    highpass_hz: int = 80,
    limiter_limit: float = 0.92,
    bitrate: str = "192k",
) -> None:
    """Align and mix reference and target tracks into a stereo AAC file."""
    delay_ms = max(0, int(round(offset_sec * 1000)))
    ref_delay_ms = max(0, int(round(-offset_sec * 1000)))

    ref_filter = (
        f"[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"volume={ref_volume}"
    )
    if ref_delay_ms > 0:
        ref_filter += f",adelay={ref_delay_ms}|{ref_delay_ms}"
    ref_filter += "[a0]"

    target_filter = (
        f"[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"highpass=f={highpass_hz},volume={target_volume}"
    )
    if delay_ms > 0:
        target_filter += f",adelay={delay_ms}|{delay_ms}"
    target_filter += "[a1]"

    filter_complex = (
        f"{ref_filter};{target_filter};"
        f"[a0][a1]amix=inputs=2:duration=longest:normalize=0,"
        f"alimiter=limit={limiter_limit}[out]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", ref_path,
        "-i", target_path,
        "-filter_complex", filter_complex,
        "-map", "[out]",
        "-c:a", "aac", "-b:a", bitrate,
        output_path,
    ]
    subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync and mix two audio files.")
    parser.add_argument("ref", help="Reference audio file (e.g., backing track / MR)")
    parser.add_argument("target", help="Target audio file (e.g., vocal recording)")
    parser.add_argument("-o", "--output", default="merged.m4a", help="Output .m4a path")
    parser.add_argument("--offset", type=float, default=None, help="Manual offset in seconds (skips auto-sync)")
    parser.add_argument("--ref-vol", type=float, default=0.45, help="Reference track volume multiplier")
    parser.add_argument("--target-vol", type=float, default=0.95, help="Target track volume multiplier")
    args = parser.parse_args()

    if args.offset is None:
        with tempfile.TemporaryDirectory() as tmpdir:
            wav1 = os.path.join(tmpdir, "ref_16k.wav")
            wav2 = os.path.join(tmpdir, "target_16k.wav")
            decode_to_mono_wav(args.ref, wav1)
            decode_to_mono_wav(args.target, wav2)
            offset_sec = estimate_offset_seconds(wav1, wav2)
            print(f"Estimated offset: {offset_sec:+.3f}s")
    else:
        offset_sec = args.offset
        print(f"Using manual offset: {offset_sec:+.3f}s")

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    mix_audio_tracks(
        args.ref,
        args.target,
        args.output,
        offset_sec=offset_sec,
        ref_volume=args.ref_vol,
        target_volume=args.target_vol,
    )
    print(f"Saved merged audio to: {args.output}")


if __name__ == "__main__":
    main()
