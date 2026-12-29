"""Public table URL contract and dependency-free QR code generation (issue #349).

The QR payload is always the canonical public table URL (``<origin>/t/<qr_token>``);
it never contains admin sessions, guest tokens, or other secrets. QR matrices are
encoded in-process (ISO/IEC 18004 byte mode, error correction level M, versions 1-10)
using only the standard library, so no third-party QR image service or native
dependency is involved. Worker/Pyodide-safe: no ``sqlite3``/``local_db`` imports.
"""

from __future__ import annotations

import html
import struct
import zlib
from urllib.parse import quote

from payments import PUBLIC_BASE_URL_ENV, env_setting, validate_public_base_url

TABLE_ROUTE_PREFIX = "/t/"
QR_MAX_VERSION = 10
QUIET_ZONE_MODULES = 4

# ISO/IEC 18004 tables for error correction level M, indexed by version (1-10).
_ECC_CODEWORDS_PER_BLOCK_M = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26]
_NUM_BLOCKS_M = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5]
_PENALTY_N1, _PENALTY_N2, _PENALTY_N3, _PENALTY_N4 = 3, 3, 40, 10


class QrEncodeError(ValueError):
    """Raised when a payload cannot be encoded in the supported QR versions."""


def table_qr_url(base_origin: str, qr_token: str) -> str:
    """Return the canonical public URL encoded in a table's QR code."""
    return f"{base_origin}{TABLE_ROUTE_PREFIX}{quote(qr_token, safe='')}"


def resolve_public_base_url(request: object | None = None) -> str:
    """Resolve the canonical public origin used in table QR payloads.

    A valid ``PUBLIC_BASE_URL`` (or Worker env binding) is authoritative. Only explicit
    local-dev/test runs (``HOMEBAR_LOCAL_DB`` set) may fall back to the request origin;
    deployments fail closed rather than deriving a printable origin from the Host header.
    """
    configured = validate_public_base_url(env_setting(request, PUBLIC_BASE_URL_ENV))
    if configured is not None:
        return configured
    if env_setting(request, "HOMEBAR_LOCAL_DB"):
        base_url = getattr(request, "base_url", None)
        if base_url is not None:
            origin = validate_public_base_url(str(base_url))
            if origin is not None:
                return origin
    raise ValueError("Public base URL is not configured")


def _get_num_raw_data_modules(version: int) -> int:
    result = (16 * version + 128) * version + 64
    if version >= 2:
        num_align = version // 7 + 2
        result -= (25 * num_align - 10) * num_align - 55
        if version >= 7:
            result -= 36
    return result


def _num_data_codewords(version: int) -> int:
    return (
        _get_num_raw_data_modules(version) // 8
        - _ECC_CODEWORDS_PER_BLOCK_M[version] * _NUM_BLOCKS_M[version]
    )


def _encode_data_codewords(data: bytes) -> tuple[int, list[int]]:
    for version in range(1, QR_MAX_VERSION + 1):
        count_bits = 8 if version < 10 else 16
        capacity_bits = _num_data_codewords(version) * 8
        used_bits = 4 + count_bits + len(data) * 8
        if len(data) < (1 << count_bits) and used_bits <= capacity_bits:
            break
    else:
        raise QrEncodeError("Data too long for QR code")

    bits: list[int] = []

    def append_bits(value: int, length: int) -> None:
        for index in range(length - 1, -1, -1):
            bits.append((value >> index) & 1)

    append_bits(0b0100, 4)  # Byte mode
    append_bits(len(data), count_bits)
    for byte in data:
        append_bits(byte, 8)
    append_bits(0, min(4, capacity_bits - len(bits)))
    append_bits(0, (8 - len(bits) % 8) % 8)
    pad_byte = 0xEC
    while len(bits) < capacity_bits:
        append_bits(pad_byte, 8)
        pad_byte ^= 0xEC ^ 0x11

    codewords: list[int] = []
    for offset in range(0, len(bits), 8):
        value = 0
        for bit in bits[offset : offset + 8]:
            value = (value << 1) | bit
        codewords.append(value)
    return version, codewords


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for index in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> index) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for index in range(len(result)):
            result[index] = _gf_mul(result[index], root)
            if index + 1 < len(result):
                result[index] ^= result[index + 1]
        root = _gf_mul(root, 2)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for byte in data:
        factor = byte ^ result[0]
        result = result[1:] + [0]
        if factor:
            for index, coefficient in enumerate(divisor):
                result[index] ^= _gf_mul(coefficient, factor)
    return result


def _add_ecc_and_interleave(version: int, data: list[int]) -> list[int]:
    num_blocks = _NUM_BLOCKS_M[version]
    block_ecc_len = _ECC_CODEWORDS_PER_BLOCK_M[version]
    raw_codewords = _get_num_raw_data_modules(version) // 8
    num_short_blocks = num_blocks - raw_codewords % num_blocks
    short_block_len = raw_codewords // num_blocks
    divisor = _rs_divisor(block_ecc_len)
    blocks: list[list[int]] = []
    offset = 0
    for block_index in range(num_blocks):
        data_len = short_block_len - block_ecc_len + (
            0 if block_index < num_short_blocks else 1
        )
        block_data = data[offset : offset + data_len]
        offset += len(block_data)
        ecc = _rs_remainder(block_data, divisor)
        if block_index < num_short_blocks:
            block_data = block_data + [0]
        blocks.append(block_data + ecc)

    result: list[int] = []
    for index in range(len(blocks[0])):
        for block_index, block in enumerate(blocks):
            if index != short_block_len - block_ecc_len or block_index >= num_short_blocks:
                result.append(block[index])
    return result


def _alignment_positions(version: int, size: int) -> list[int]:
    if version == 1:
        return []
    num_align = version // 7 + 2
    numerator = version * 4 + 4
    denominator = num_align * 2 - 2
    step = (
        26
        if version == 32
        else ((numerator + denominator - 1) // denominator) * 2
    )
    result = [6]
    position = size - 7
    while len(result) < num_align:
        result.insert(1, position)
        position -= step
    return result


def _draw_format(
    set_function: object, size: int, mask: int
) -> None:
    data = mask  # Error correction level M has format bits 00.
    remainder = data
    for _ in range(10):
        remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
    bits = ((data << 10) | remainder) ^ 0x5412

    def bit(index: int) -> bool:
        return bool((bits >> index) & 1)

    for index in range(6):
        set_function(8, index, bit(index))  # type: ignore[operator]
    set_function(8, 7, bit(6))  # type: ignore[operator]
    set_function(8, 8, bit(7))  # type: ignore[operator]
    set_function(7, 8, bit(8))  # type: ignore[operator]
    for index in range(9, 15):
        set_function(14 - index, 8, bit(index))  # type: ignore[operator]
    for index in range(8):
        set_function(size - 1 - index, 8, bit(index))  # type: ignore[operator]
    for index in range(8, 15):
        set_function(8, size - 15 + index, bit(index))  # type: ignore[operator]
    set_function(8, size - 8, True)  # type: ignore[operator]


def _draw_version(set_function: object, size: int, version: int) -> None:
    remainder = version
    for _ in range(12):
        remainder = (remainder << 1) ^ ((remainder >> 11) * 0x1F25)
    bits = (version << 12) | remainder
    for index in range(18):
        color = bool((bits >> index) & 1)
        a = size - 11 + index % 3
        b = index // 3
        set_function(a, b, color)  # type: ignore[operator]
        set_function(b, a, color)  # type: ignore[operator]


def _mask_bit(mask: int, x: int, y: int) -> bool:
    if mask == 0:
        return (x + y) % 2 == 0
    if mask == 1:
        return y % 2 == 0
    if mask == 2:
        return x % 3 == 0
    if mask == 3:
        return (x + y) % 3 == 0
    if mask == 4:
        return (x // 3 + y // 2) % 2 == 0
    if mask == 5:
        return x * y % 2 + x * y % 3 == 0
    if mask == 6:
        return (x * y % 2 + x * y % 3) % 2 == 0
    return ((x + y) % 2 + x * y % 3) % 2 == 0


def _build_matrix(version: int, codewords: list[int], mask: int) -> list[list[bool]]:
    size = version * 4 + 17
    modules = [[False] * size for _ in range(size)]
    is_function = [[False] * size for _ in range(size)]

    def set_function(x: int, y: int, dark: bool) -> None:
        modules[y][x] = dark
        is_function[y][x] = True

    for index in range(size):
        set_function(6, index, index % 2 == 0)
        set_function(index, 6, index % 2 == 0)

    def draw_finder(center_x: int, center_y: int) -> None:
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                distance = max(abs(dx), abs(dy))
                x = center_x + dx
                y = center_y + dy
                if 0 <= x < size and 0 <= y < size:
                    set_function(x, y, distance != 2 and distance != 4)

    draw_finder(3, 3)
    draw_finder(size - 4, 3)
    draw_finder(3, size - 4)

    positions = _alignment_positions(version, size)
    last = len(positions) - 1
    for i, center_x in enumerate(positions):
        for j, center_y in enumerate(positions):
            if (
                (i == 0 and j == 0)
                or (i == 0 and j == last)
                or (i == last and j == 0)
            ):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    set_function(
                        center_x + dx,
                        center_y + dy,
                        max(abs(dx), abs(dy)) != 1,
                    )

    _draw_format(set_function, size, mask)
    if version >= 7:
        _draw_version(set_function, size, version)

    bit_index = 0
    total_bits = len(codewords) * 8
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        upward = ((right + 1) & 2) == 0
        for vertical in range(size):
            y = size - 1 - vertical if upward else vertical
            for offset in range(2):
                x = right - offset
                if not is_function[y][x] and bit_index < total_bits:
                    modules[y][x] = bool(
                        (codewords[bit_index >> 3] >> (7 - (bit_index & 7))) & 1
                    )
                    bit_index += 1
        right -= 2

    for y in range(size):
        for x in range(size):
            if not is_function[y][x] and _mask_bit(mask, x, y):
                modules[y][x] = not modules[y][x]
    return modules


def _finder_add_history(run_length: int, history: list[int], size: int) -> None:
    if history[0] == 0:
        run_length += size
    history.pop()
    history.insert(0, run_length)


def _finder_count_patterns(history: list[int]) -> int:
    n = history[1]
    core = (
        n > 0
        and history[2] == n
        and history[3] == n * 3
        and history[4] == n
        and history[5] == n
    )
    return (
        (1 if core and history[0] >= n * 4 and history[6] >= n else 0)
        + (1 if core and history[6] >= n * 4 and history[0] >= n else 0)
    )


def _finder_terminate_and_count(
    run_color: bool, run_length: int, history: list[int], size: int
) -> int:
    if run_color:
        _finder_add_history(run_length, history, size)
        run_length = 0
    run_length += size
    _finder_add_history(run_length, history, size)
    return _finder_count_patterns(history)


def _penalty_score(modules: list[list[bool]]) -> int:
    size = len(modules)
    result = 0
    for y in range(size):
        run_color = False
        run_length = 0
        history = [0] * 7
        for x in range(size):
            if modules[y][x] == run_color:
                run_length += 1
                if run_length == 5:
                    result += _PENALTY_N1
                elif run_length > 5:
                    result += 1
            else:
                _finder_add_history(run_length, history, size)
                if not run_color:
                    result += _finder_count_patterns(history) * _PENALTY_N3
                run_color = modules[y][x]
                run_length = 1
        result += (
            _finder_terminate_and_count(run_color, run_length, history, size)
            * _PENALTY_N3
        )
    for x in range(size):
        run_color = False
        run_length = 0
        history = [0] * 7
        for y in range(size):
            if modules[y][x] == run_color:
                run_length += 1
                if run_length == 5:
                    result += _PENALTY_N1
                elif run_length > 5:
                    result += 1
            else:
                _finder_add_history(run_length, history, size)
                if not run_color:
                    result += _finder_count_patterns(history) * _PENALTY_N3
                run_color = modules[y][x]
                run_length = 1
        result += (
            _finder_terminate_and_count(run_color, run_length, history, size)
            * _PENALTY_N3
        )
    for y in range(size - 1):
        for x in range(size - 1):
            color = modules[y][x]
            if (
                color == modules[y][x + 1]
                and color == modules[y + 1][x]
                and color == modules[y + 1][x + 1]
            ):
                result += _PENALTY_N2
    dark = sum(1 for row in modules for value in row if value)
    total = size * size
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    return result + k * _PENALTY_N4


def qr_modules(text: str) -> list[list[bool]]:
    """Encode ``text`` as a byte-mode QR matrix (ECC M, smallest version 1-10)."""
    version, data_codewords = _encode_data_codewords(text.encode("utf-8"))
    all_codewords = _add_ecc_and_interleave(version, data_codewords)
    best_matrix: list[list[bool]] | None = None
    best_penalty: int | None = None
    for mask in range(8):
        matrix = _build_matrix(version, all_codewords, mask)
        penalty = _penalty_score(matrix)
        if best_penalty is None or penalty < best_penalty:
            best_penalty = penalty
            best_matrix = matrix
    assert best_matrix is not None
    return best_matrix


def qr_svg(text: str, *, label: str, border: int = QUIET_ZONE_MODULES) -> str:
    """Return a deterministic SVG string for a scannable QR code."""
    modules = qr_modules(text)
    size = len(modules)
    total = size + border * 2
    segments: list[str] = []
    for y, row in enumerate(modules):
        x = 0
        while x < size:
            if not row[x]:
                x += 1
                continue
            start = x
            while x < size and row[x]:
                x += 1
            width = x - start
            segments.append(
                f"M{start + border},{y + border}h{width}v1h-{width}z"
            )
    title = html.escape(f"QR code for table {label}", quote=True)
    path = " ".join(segments)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'role="img" aria-label="{title}" shape-rendering="crispEdges">'
        f"<title>{title}</title>"
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<path d="{path}" fill="#000000"/>'
        f"</svg>"
    )


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def qr_png(
    text: str, *, scale: int = 8, border: int = QUIET_ZONE_MODULES
) -> bytes:
    """Return deterministic 8-bit grayscale PNG bytes for a scannable QR code."""
    modules = qr_modules(text)
    size = len(modules) + border * 2
    dimension = size * scale
    raw = bytearray()
    for module_y in range(size):
        y = module_y - border
        pixels = bytearray()
        for module_x in range(size):
            x = module_x - border
            dark = (
                0 <= y < len(modules)
                and 0 <= x < len(modules)
                and modules[y][x]
            )
            pixels.extend(b"\x00" * scale if dark else b"\xff" * scale)
        scanline = b"\x00" + bytes(pixels)
        for _ in range(scale):
            raw.extend(scanline)
    header = struct.pack(">IIBBBBB", dimension, dimension, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )
