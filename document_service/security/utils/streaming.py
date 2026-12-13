import hashlib
import os
from dataclasses import dataclass


@dataclass
class StreamInspection:

    file_size: int
    sha256: str
    header: bytes


def inspect_file_stream(
    file_path: str,
    max_size: int,
    chunk_size: int = 1024 * 1024,
) -> StreamInspection:

    digest = hashlib.sha256()

    total_size = 0
    header = bytearray()

    with open(file_path, "rb") as f:

        while True:

            chunk = f.read(chunk_size)

            if not chunk:
                break

            total_size += len(chunk)

            if total_size > max_size:
                raise ValueError(
                    f"File exceeds maximum size of {max_size} bytes"
                )

            digest.update(chunk)

            if len(header) < 16:

                remaining = 16 - len(header)

                header.extend(chunk[:remaining])

    actual_size = os.path.getsize(file_path)

    if actual_size != total_size:
        raise ValueError("File changed during inspection")

    return StreamInspection(
        file_size=total_size,
        sha256=digest.hexdigest(),
        header=bytes(header),
    )


_BOMS = [
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
]


def decode_text_bytes(raw: bytes) -> tuple[str, str]:
    """Decode a text-family payload the way the ingestion parsers accept it.

    Honours Unicode BOMs (UTF-8/16/32), then strict UTF-8, then Windows-1252
    (common for Excel/Windows exports). Raises ``UnicodeDecodeError`` when a
    cp1252 fallback still looks binary (NUL bytes or >1% C0 controls other
    than tab/LF/CR) so binaries cannot masquerade as text.
    """
    for bom, encoding in _BOMS:
        if raw.startswith(bom):
            return raw.decode(encoding), encoding
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    if b"\x00" in raw:
        raise UnicodeDecodeError("cp1252", raw, 0, 1, "NUL bytes in text payload")
    text = raw.decode("cp1252")
    if text:
        controls = sum(1 for ch in text if ord(ch) < 0x20 and ch not in "\t\n\r")
        if controls / len(text) > 0.01:
            raise UnicodeDecodeError(
                "cp1252", raw, 0, 1, "binary-like control character ratio"
            )
    return text, "cp1252"