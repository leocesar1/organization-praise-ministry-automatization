import re
import unicodedata
from unidecode import unidecode
from core.models import MusicMetadata

INSTRUMENTS = {
    "baixo", "bateria", "guitarra", "teclado", "violao",
    "vocal", "voz", "vozes", "piano", "contrabaixo", "percussao", "acustico",
    "back", "backing", "soprano", "tenor", "contralto", "baritono",
    "mix", "geral", "mix geral", "vs", "playback", "guia", "guias",
    "click", "metronomo", "metais", "cordas", "strings", "sax",
    "trompete", "trombone", "synth", "pad", "pads", "loop", "loops",
    "violino", "cello", "flauta", "banda", "todos"
}

def normalize_compass(compass: str) -> str:
    """Normalizes compass strings like '4.4', '6 1.8' to '4/4', '6/8'."""
    compass = compass.replace(".", "/").replace(" ", "")
    if "1/8" in compass or "1.8" in compass:
        compass = compass.replace("1/8", "/8").replace("1.8", "/8")
    if "2/4" in compass or "2.4" in compass:
        compass = compass.replace("2/4", "/4").replace("2.4", "/4")
    return compass.strip()

_KEY_PATTERN = re.compile(r"^([A-G][#b]?)(m|min|maj|M)?$")
_KEY_BPM_PATTERN = re.compile(
    r"^([A-G][#b]?(?:m|min|maj|M)?)(?:\s*[-–—]\s*|\s+)([\d]+(?:[.,]\d+)?)\s*bpm\b.*$",
    re.IGNORECASE,
)
_BPM_KEY_PATTERN = re.compile(
    r"^([\d]+(?:[.,]\d+)?)\s*bpm\s*[-–—]\s*([A-G][#b]?(?:m|min|maj|M)?)$",
    re.IGNORECASE,
)
_BPM_PATTERN = re.compile(r"^([\d]+(?:[.,]\d+)?)\s*bpm\b.*$", re.IGNORECASE)
_COMPASS_PATTERN = re.compile(r"^\d+\s*(?:[./]|\s+1[./])\s*\d+$")


def _is_valid_key(value: str) -> bool:
    return bool(_KEY_PATTERN.match(value.strip()))


def _is_key_bpm(value: str) -> bool:
    stripped = value.strip()
    return bool(_KEY_BPM_PATTERN.match(stripped) or _BPM_KEY_PATTERN.match(stripped))


def parse_music_metadata(folder_name: str) -> MusicMetadata:
    """
    Padrão A: Nome [Elite?] _ Tom _ Artista(s) _ BPMbpm _ Compasso
    Padrão B: Instrumento _ Nome [Elite?] _ Tom _ Artista(s) _ BPMbpm _ Compasso
    """
    segments = [s.strip() for s in folder_name.split(" _ ")]
    
    first_normalized = unidecode(segments[0].strip()).lower()
    # Padrão B começa com um instrumento/voz conhecido ou tem 6+ segmentos com tom no índice 2
    is_pattern_b = first_normalized in INSTRUMENTS or (
        len(segments) >= 6 and _is_valid_key(segments[2]) and not _is_key_bpm(segments[-2])
    )
    
    instrument = None
    if is_pattern_b:
        instrument = segments[0].strip()
        segments = segments[1:]
    
    if len(segments) >= 5 and _is_valid_key(segments[1]) and not _is_key_bpm(segments[-2]):
        name_segment = segments[0]
        key = segments[1]
        artist = segments[2]
        bpm_str = segments[-2]
        compass_str = segments[-1]
    elif len(segments) == 4 and _is_valid_key(segments[1]) and not _is_key_bpm(segments[-1]):
        # Padrão A sem compasso
        name_segment = segments[0]
        key = segments[1]
        artist = segments[2]
        bpm_str = segments[3]
        compass_str = "4/4" # fallback
    elif len(segments) >= 3:
        # Fallback semântico para nomes com separadores extras (ex: medleys) ou tom+BPM no mesmo segmento
        remaining = list(segments)
        compass_str = "4/4"
        if _COMPASS_PATTERN.match(remaining[-1]):
            compass_str = remaining.pop()

        key = ""
        bpm_str = "0BPM"

        if remaining:
            key_bpm_match = _KEY_BPM_PATTERN.match(remaining[-1])
            bpm_key_match = _BPM_KEY_PATTERN.match(remaining[-1])
            bpm_match = _BPM_PATTERN.match(remaining[-1])

            if key_bpm_match:
                key = key_bpm_match.group(1)
                bpm_str = key_bpm_match.group(2)
                remaining.pop()
            elif bpm_key_match:
                bpm_str = bpm_key_match.group(1)
                key = bpm_key_match.group(2)
                remaining.pop()
            elif bpm_match:
                bpm_str = bpm_match.group(1)
                remaining.pop()
                if remaining and _is_valid_key(remaining[-1]):
                    key = remaining.pop()

        if key:
            if len(remaining) >= 2:
                artist = remaining[-1]
                name_segment = " / ".join(remaining[:-1])
            elif len(remaining) == 1:
                name_segment = remaining[0]
                artist = ""
            else:
                name_segment = ""
                artist = ""
        else:
            key_idx = next((idx for idx in range(1, len(remaining)) if _is_valid_key(remaining[idx])), None)
            if key_idx is not None:
                key = remaining[key_idx]
                name_segment = " / ".join(remaining[:key_idx])
                artist = " / ".join(remaining[key_idx + 1:])
            else:
                name_segment = segments[0]
                key = segments[1]
                artist = segments[2]
                bpm_str = segments[3] if len(segments) > 3 else "0BPM"
                compass_str = segments[4] if len(segments) > 4 else "4/4"
    else:
        # Fallback genérico para menos segmentos
        name_segment = segments[0] if len(segments) > 0 else ""
        key = segments[1] if len(segments) > 1 else ""
        artist = segments[2] if len(segments) > 2 else ""
        bpm_str = segments[3] if len(segments) > 3 else "0BPM"
        compass_str = segments[4] if len(segments) > 4 else "4/4"

    elite = False
    name = name_segment
    if "[Elite]" in name_segment or "[ELITE]" in name_segment or "(Elite)" in name_segment:
        elite = True
        name = re.sub(r'\[Elite\]|\[ELITE\]|\(Elite\)', '', name_segment, flags=re.IGNORECASE)
        name = re.sub(r'\s{2,}', ' ', name).strip()

    bpm = 0.0
    try:
        bpm_match = re.search(r'([\d.]+)', bpm_str)
        if bpm_match:
            bpm = float(bpm_match.group(1).replace(',', '.'))
    except ValueError:
        pass
    
    name = unicodedata.normalize('NFC', name.strip())
    artist = unicodedata.normalize('NFC', artist.strip())
    compass = normalize_compass(compass_str)
    
    return MusicMetadata(
        name=name,
        artist=artist,
        key=key,
        bpm=bpm,
        compass=compass,
        elite=elite,
        instrument=instrument
    )
