#!/usr/bin/env python3
"""Извлекает полезную нагрузку (BSCD-контейнер) из кэша шейдеров Scrap Mechanic.

Формат Cache/Shaders/Release/shaders.sbc (GenericCache.cpp):
    [u32 version=1][u32 count][u32 lz4_compressed_size][u32 decompressed_size]
    [u32 cache_id][lz4-block данные]

Развёрнутый буфер (walk из DX11ShaderCompiler.cpp):
    [u16 A][A x u64 (офсеты)][u32 B][B x (u64 hash, u16 idx)][u16 C][C x 16]
    [u64 payload_size][BSCD payload]

Payload кормится D3DDecompressShaders (см. tools/d3dtool) -> 4232 DXBC-шейдеров.
"""
import struct
import sys
from pathlib import Path

import lz4.block


def extract(sbc_path: Path, out_path: Path) -> int:
    sbc = sbc_path.read_bytes()
    ver, count, comp_size, decomp_size = struct.unpack_from("<IIII", sbc, 0)
    if ver != 1:
        raise SystemExit(f"неизвестная версия кэша: {ver}")
    if 20 + comp_size != len(sbc):
        raise SystemExit("размеры не сходятся, файл повреждён?")

    buf = lz4.block.decompress(sbc[20:], uncompressed_size=decomp_size)

    a = struct.unpack_from("<H", buf, 0)[0]
    off = 2 + a * 8
    b = struct.unpack_from("<I", buf, off)[0]
    off += 4 + b * 10
    c = struct.unpack_from("<H", buf, off)[0]
    off += 2 + c * 16
    payload_size = struct.unpack_from("<Q", buf, off)[0]
    off += 8
    payload = buf[off:off + payload_size]

    if payload[:4] != b"BSCD":
        raise SystemExit(f"ожидался BSCD, получено {payload[:4]!r}")
    out_path.write_bytes(payload)
    print(f"A={a} B={b} C={c}; payload {payload_size} байт → {out_path}")
    print(f"Дальше: wine d3dtool2.exe decompress <payload> <outdir> 0 {a}")
    return a


if __name__ == "__main__":
    sbc = Path(sys.argv[1] if len(sys.argv) > 1 else
               "~/.local/share/Steam/steamapps/common/Scrap Mechanic/Cache/Shaders/Release/shaders.sbc"
               ).expanduser()
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "shader_payload.bin")
    extract(sbc, out)
