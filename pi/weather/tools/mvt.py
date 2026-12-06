"""Minimal Mapbox Vector Tile reader (standard library only): enough to pull named
points out of one layer. Used by build_towns.py."""
import gzip
import math
import struct


def _varint(b, i):
    shift = result = 0
    while True:
        c = b[i]
        i += 1
        result |= (c & 0x7F) << shift
        if not c & 0x80:
            return result, i
        shift += 7


def _fields(b):
    """Yield (field number, wire type, value) for one protobuf message."""
    i, n = 0, len(b)
    while i < n:
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 1:
            v, i = b[i:i + 8], i + 8
        elif wt == 2:
            ln, i = _varint(b, i)
            v, i = b[i:i + ln], i + ln
        elif wt == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError(f"wire type {wt}")
        yield f, wt, v


def _packed(b):
    out, i = [], 0
    while i < len(b):
        v, i = _varint(b, i)
        out.append(v)
    return out


def _zz(v):
    return (v >> 1) ^ -(v & 1)


def _value(b):
    for f, wt, v in _fields(b):
        if f == 1:
            return v.decode("utf-8", "replace")
        if f == 2:
            return struct.unpack("<f", v)[0]
        if f == 3:
            return struct.unpack("<d", v)[0]
        if f in (4, 5):
            return v if f == 5 or v < (1 << 63) else v - (1 << 64)
        if f == 6:
            return _zz(v)
        if f == 7:
            return bool(v)
    return None


def points(data, layer, z, x, y):
    """[(lon, lat, props)] for the point features of `layer` in one tile."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    out = []
    for f, _, lb in _fields(data):
        if f != 3:
            continue
        name, feats, keys, vals, extent = None, [], [], [], 4096
        for lf, _, lv in _fields(lb):
            if lf == 1:
                name = lv.decode()
            elif lf == 2:
                feats.append(lv)
            elif lf == 3:
                keys.append(lv.decode())
            elif lf == 4:
                vals.append(_value(lv))
            elif lf == 5:
                extent = lv
        if name != layer:
            continue
        for fb in feats:
            tags, geom, gtype = [], [], 0
            for ff, _, fv in _fields(fb):
                if ff == 2:
                    tags = _packed(fv)
                elif ff == 3:
                    gtype = fv
                elif ff == 4:
                    geom = _packed(fv)
            if gtype != 1 or len(geom) < 3:
                continue
            px, py = _zz(geom[1]), _zz(geom[2])
            n = 2 ** z
            lon = (x + px / extent) / n * 360.0 - 180.0
            lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + py / extent) / n))))
            props = {keys[tags[k]]: vals[tags[k + 1]] for k in range(0, len(tags) - 1, 2)}
            out.append((lon, lat, props))
    return out
