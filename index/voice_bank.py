"""Byte ranges of untranscoded HCA streams inside a Campus ACB."""
import re
import struct


def valid_bank_path(path):
    return isinstance(path, str) and re.fullmatch(r'banks/[A-Za-z0-9_-]+\.acb', path) is not None


def valid_range(path, offset, length, bank_size):
    return (valid_bank_path(path)
            and all(type(value) is int for value in (offset, length, bank_size))
            and offset > 0 and length > 0 and offset + length <= bank_size)


def _awb(data):
    """Find the embedded bank through the ACB's single @UTF header row."""
    if data[:4] != b'@UTF':
        raise ValueError('not_an_acb')
    rows, strings, binary, _, fields, width, count = struct.unpack_from('>HIIIHHI', data, 10)
    if count != 1 or not 24 <= rows <= rows + width <= strings <= binary <= len(data) - 8:
        raise ValueError('invalid_acb_layout')
    column, value = 32, 8 + rows
    sizes = (1, 1, 2, 2, 4, 4, 8, 8, 4, 8, 4, 8, 16)
    for _ in range(fields):
        flags, name_offset = struct.unpack_from('>BI', data, column)
        column += 5
        kind, storage = flags & 15, flags & 0xf0
        if kind >= len(sizes) or storage not in (0x10, 0x30, 0x50):
            raise ValueError('unsupported_acb_column')
        if data.startswith(b'AwbFile\0', 8 + strings + name_offset):
            if kind != 11 or storage == 0x10:
                raise ValueError('invalid_awb_field')
            offset, length = struct.unpack_from('>II', data, column if storage == 0x30 else value)
            base = 8 + binary + offset
            if length < 16 or base + length > len(data) or data[base:base+4] != b'AFS2':
                raise ValueError('invalid_embedded_awb')
            return base, length
        if storage == 0x30:
            column += sizes[kind]
        elif storage == 0x50:
            value += sizes[kind]
    raise ValueError('missing_embedded_awb')


def _hca(data, start, end):
    if end - start < 32 or data[start:start+4] != b'HCA\0' or data[start+8:start+12] != b'fmt\0':
        raise ValueError('invalid_hca_header')
    header, = struct.unpack_from('>H', data, start + 6)
    channels = data[start + 12]
    rate = int.from_bytes(data[start+13:start+16], 'big')
    frames, delay, padding = struct.unpack_from('>IHH', data, start + 16)
    codec, frame_size = struct.unpack_from('>4sH', data, start + 24)
    samples = frames * 1024 - delay - padding
    # An AWB entry may include padding. Send only the actual HCA header and frames.
    length = header + frames * frame_size
    if (codec not in (b'comp', b'dec\0') or header < 32 or not frame_size or not channels
            or not rate or samples <= 0 or start + length > end):
        raise ValueError('invalid_hca_frames')
    cipher = data.find(b'ciph', start + 30, start + header - 2)
    if cipher >= 0 and data[cipher+4:cipher+6] not in (b'\0\0', b'\0\1'):
        raise ValueError('unsupported_hca_cipher')
    return {'offset': start, 'length': length, 'sample_count': samples,
            'sample_rate': rate, 'channels': channels}


def bank_ranges(data):
    """Return one range for each physical stream, in vgmstream subsong order."""
    base, size = _awb(data)
    width, id_width, count, alignment = struct.unpack_from('<BHIH', data, base + 5)
    table = 16 + count * id_width
    table_end = table + (count + 1) * width
    if (width not in (2, 4, 8) or id_width not in (2, 4) or not count or not alignment
            or table_end > size):
        raise ValueError('invalid_awb_table')
    fmt = {2: '<H', 4: '<I', 8: '<Q'}[width]
    ranges = []
    previous, = struct.unpack_from(fmt, data, base + table)
    if previous < table_end:
        raise ValueError('invalid_awb_offset')
    for index in range(count):
        end, = struct.unpack_from(fmt, data, base + table + (index + 1) * width)
        # Alignment is relative to the AWB, not the containing ACB.
        start = previous + (-previous % alignment)
        if not start < end <= size:
            raise ValueError('invalid_awb_range')
        ranges.append(_hca(data, base + start, base + end))
        previous = end
    return ranges
