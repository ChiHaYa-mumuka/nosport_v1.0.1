#!/usr/bin/env python3
"""WMPF 调试协议 (protobuf) 编解码。

协议源自 WMPFDebugger (github.com/evi0s/WMPFDebugger) 的
WARemoteDebugProtobuf.js + RemoteDebugCodex.js，字段号已用实测 setupContext
帧交叉验证。

外层帧 = WARemoteDebug_DebugMessage:
  field1 = seq          (varint)
  field2 = after/delay  (varint, 通常缺省)
  field3 = category     (string)   e.g. "setupContext" / "chromeDevtools" / "chromeDevtoolsResult"
  field4 = data         (bytes)    = 内层消息（可能 zlib 压缩）
  field5 = compressAlgo (varint)   1 = Zlib
  field6 = originalSize (varint)   解压后长度（未压缩时为 0）

内层 (category=chromeDevtools / chromeDevtoolsResult) = WARemoteDebug_ChromeDevtools:
  field1 = opId         (varint)
  field2 = payload      (string)   = CDP JSON 字符串
  field3 = jscontextId  (varint)

压缩: zlib (deflate + zlib 头, 即 78 9c 开头)，对应 Python zlib.compress / zlib.decompress。
"""

from __future__ import annotations

import zlib


# --------------------------------------------------------------------------- #
# 基础 varint
# --------------------------------------------------------------------------- #

def encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _parse_varint(b: bytes, i: int):
    result = 0
    shift = 0
    while True:
        byte = b[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, i
        shift += 7


# --------------------------------------------------------------------------- #
# 字段编码 (wire 0 = varint, wire 2 = length-delimited)
# --------------------------------------------------------------------------- #

def f_varint(field_no: int, n: int) -> bytes:
    return encode_varint((field_no << 3) | 0) + encode_varint(n)


def f_bytes(field_no: int, data: bytes) -> bytes:
    return encode_varint((field_no << 3) | 2) + encode_varint(len(data)) + data


def f_str(field_no: int, s: str) -> bytes:
    return f_bytes(field_no, s.encode("utf-8"))


# --------------------------------------------------------------------------- #
# 消息编码
# --------------------------------------------------------------------------- #

def encode_chrome_devtools(op_id: int, payload: str, jscontext_id: int = 0) -> bytes:
    out = bytearray()
    out += f_varint(1, op_id)
    out += f_str(2, payload)
    out += f_varint(3, jscontext_id)
    return bytes(out)


def encode_debug_message(seq: int, category: str, data: bytes,
                         compress_algo: int = 0, original_size: int = 0) -> bytes:
    out = bytearray()
    out += f_varint(1, seq)
    out += f_str(3, category)
    out += f_bytes(4, data)
    out += f_varint(5, compress_algo)
    if original_size:
        out += f_varint(6, original_size)
    return bytes(out)


def wrap_cdp(op_id: int, cdp_json: str, seq: int) -> bytes:
    """把一条 CDP JSON 命令包装成可直接发给小程序的 DebugMessage 二进制帧。

    compressAlgo=0（不压缩），与 WMPFDebugger index.ts 的写法一致。
    """
    inner = encode_chrome_devtools(op_id, cdp_json, 0)
    return encode_debug_message(seq, "chromeDevtools", inner, 0, 0)


# --------------------------------------------------------------------------- #
# 消息解码
# --------------------------------------------------------------------------- #

def parse_pb_fields(b: bytes) -> dict:
    """解析 protobuf 字段，返回 {field_no: value}。

    value: wire0 -> int, wire2 -> bytes, wire5 -> bytes(4B)。单次出现的字段用 dict
    覆盖（本协议字段均不重复）。
    """
    i = 0
    fields: dict = {}
    while i < len(b):
        try:
            tag, i = _parse_varint(b, i)
        except IndexError:
            break
        field_no = tag >> 3
        wire = tag & 7
        if wire == 0:
            val, i = _parse_varint(b, i)
        elif wire == 2:
            length, i = _parse_varint(b, i)
            val = b[i:i + length]
            i += length
        elif wire == 5:
            val = b[i:i + 4]
            i += 4
        else:
            break
        fields[field_no] = val
    return fields


def decode_debug_message(b: bytes) -> dict:
    """解析外层 DebugMessage 帧。

    返回 {seq, category, data, compress_algo, original_size}；若 compress_algo&1
    则 data 已 zlib 解压。
    """
    fields = parse_pb_fields(b)
    cat = fields.get(3, b"")
    if isinstance(cat, bytes):
        cat = cat.decode("utf-8", "replace")
    data = fields.get(4, b"")
    compress_algo = fields.get(5, 0)
    if isinstance(data, bytes) and (compress_algo & 1):
        try:
            data = zlib.decompress(data)
        except Exception:  # noqa: BLE001
            pass
    return {
        "seq": fields.get(1, 0),
        "category": cat,
        "data": data,
        "compress_algo": compress_algo,
        "original_size": fields.get(6, 0),
    }


def decode_chrome_devtools(data: bytes) -> dict:
    fields = parse_pb_fields(data)
    payload = fields.get(2, b"")
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", "replace")
    return {
        "op_id": fields.get(1, 0),
        "payload": payload,
        "jscontext_id": fields.get(3, 0),
    }
