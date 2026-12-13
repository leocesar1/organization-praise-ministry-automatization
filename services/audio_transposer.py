from concurrent.futures import ThreadPoolExecutor
import logging
import os
import subprocess
import tempfile
from typing import Dict

logger = logging.getLogger(__name__)

DEFAULT_MP3_BITRATE_KBPS = 96
DEFAULT_MAX_WORKERS = min(12, os.cpu_count() or 4)


def _rubberband_available() -> bool:
    """Verifica se o binário rubberband está disponível no PATH."""
    try:
        subprocess.run(
            ["rubberband", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def _ffmpeg_available() -> bool:
    """Verifica se o ffmpeg está disponível no PATH."""
    try:
        subprocess.run(
            ["ffmpeg", "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def decode_to_wav(content: bytes, out_wav_path: str) -> None:
    """Decodifica qualquer formato de áudio suportado para WAV PCM via ffmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i", "pipe:0",
        "-vn",
        "-acodec", "pcm_s16le",
        out_wav_path,
    ]
    result = subprocess.run(cmd, input=content, capture_output=True, timeout=180)
    if result.returncode != 0:
        stderr_msg = result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"ffmpeg falhou ao decodificar áudio: {stderr_msg[-500:]}")


def encode_wav_to_mp3(wav_path: str, bitrate_kbps: int = DEFAULT_MP3_BITRATE_KBPS) -> bytes:
    """Codifica um arquivo WAV para MP3 em memória via ffmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i", wav_path,
        "-vn",
        "-map_metadata", "-1",
        "-acodec", "libmp3lame",
        "-b:a", f"{bitrate_kbps}k",
        "-f", "mp3",
        "pipe:1",
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=180)
    if result.returncode != 0:
        stderr_msg = result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"ffmpeg falhou ao codificar MP3: {stderr_msg[-500:]}")
    return result.stdout


def transpose_wav_file(in_wav_path: str, out_wav_path: str, semitones: int, fine: bool = False, formant: bool = True) -> None:
    """Aplica pitch shift em um arquivo WAV usando o Rubber Band CLI."""
    cmd = ["rubberband", "-q"]
    cmd.append("-3" if fine else "-2")
    if formant:
        cmd.append("-F")
    cmd.extend(["-p", str(semitones), in_wav_path, out_wav_path])

    result = subprocess.run(cmd, capture_output=True, timeout=300)
    if result.returncode != 0:
        stderr_msg = result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"rubberband falhou ({semitones:+d} st): {stderr_msg[-500:]}")


def transpose_audio(
    content: bytes,
    semitones: int,
    bitrate_kbps: int = DEFAULT_MP3_BITRATE_KBPS,
    fine: bool = False,
) -> bytes:
    """Transpõe um único áudio em `semitones` semitons, retornando bytes MP3."""
    if semitones == 0:
        return content

    if not _ffmpeg_available():
        raise RuntimeError("ffmpeg não está disponível no PATH. Instale com: brew install ffmpeg")
    if not _rubberband_available():
        raise RuntimeError("rubberband não está disponível no PATH. Instale com: brew install rubberband")

    with tempfile.TemporaryDirectory() as tmpdir:
        in_wav = os.path.join(tmpdir, "in.wav")
        out_wav = os.path.join(tmpdir, "out.wav")
        decode_to_wav(content, in_wav)
        transpose_wav_file(in_wav, out_wav, semitones, fine=fine)
        return encode_wav_to_mp3(out_wav, bitrate_kbps=bitrate_kbps)


def transpose_renders_for_semitones(
    render_files: Dict[str, bytes],
    semitones_list: list[int],
    bitrate_kbps: int = DEFAULT_MP3_BITRATE_KBPS,
    fine: bool = False,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> Dict[int, Dict[str, bytes]]:
    """Transpõe todas as faixas de `render_files` para cada deslocamento em `semitones_list`.

    Decodifica cada faixa original para WAV apenas uma vez e processa as transposições
    em paralelo. Retorna `{semitones: {filename_mp3: bytes}}`.
    """
    if not render_files or not semitones_list:
        return {}

    if not _ffmpeg_available():
        raise RuntimeError("ffmpeg não está disponível no PATH. Instale com: brew install ffmpeg")
    if not _rubberband_available():
        raise RuntimeError("rubberband não está disponível no PATH. Instale com: brew install rubberband")

    results: Dict[int, Dict[str, bytes]] = {st: {} for st in semitones_list}

    with tempfile.TemporaryDirectory() as tmpdir:
        decode_jobs = []
        jobs = []
        for idx, (filename, content) in enumerate(render_files.items()):
            stem, _ = os.path.splitext(filename)
            mp3_name = f"{stem}.mp3"

            in_wav = os.path.join(tmpdir, f"src_{idx}.wav")
            decode_jobs.append((filename, content, in_wav))

            for st in semitones_list:
                if st == 0:
                    results[st][mp3_name] = content
                    continue
                out_wav = os.path.join(tmpdir, f"out_{idx}_{st}.wav")
                jobs.append((st, mp3_name, in_wav, out_wav))

        def _decode_job(item: tuple[str, bytes, str]) -> None:
            fname, raw_bytes, wav_path = item
            logger.info(f"Decodificando '{fname}' para transposição...")
            decode_to_wav(raw_bytes, wav_path)

        def _process_job(job: tuple[int, str, str, str]) -> tuple[int, str, bytes]:
            st, mp3_name, in_wav, out_wav = job
            transpose_wav_file(in_wav, out_wav, st, fine=fine)
            mp3_bytes = encode_wav_to_mp3(out_wav, bitrate_kbps=bitrate_kbps)
            return st, mp3_name, mp3_bytes

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            list(executor.map(_decode_job, decode_jobs))
            for st, mp3_name, mp3_bytes in executor.map(_process_job, jobs):
                results[st][mp3_name] = mp3_bytes

    return results
