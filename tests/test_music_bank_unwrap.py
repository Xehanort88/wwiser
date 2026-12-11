import io
import struct
import tempfile
import unittest
from pathlib import Path
from wwiser.tools import wbank_unwrap as u


def bank(endian='<'):
    def chunk(tag, data):
        return struct.pack(endian+'4sI',tag,len(data))+data
    return chunk(b'BKHD',struct.pack(endian+'II',134,123))+chunk(b'HIRC',struct.pack(endian+'I',0))


class UnwrapTests(unittest.TestCase):
    def test_little_and_big_endian(self):
        for endian in ('<','>'):
            self.assertEqual(u.payload_offset(io.BytesIO(b'wrapper'+bank(endian))),7)

    def test_false_header_ignored(self):
        prefix=b'BKHDgarbage'  # an embedded signature is not enough
        self.assertEqual(u.payload_offset(io.BytesIO(b'X'+prefix+bank())),len(prefix)+1)

    def test_raw_truncated_and_unknown(self):
        for data in (bank(),b'AKBK'+bank(),b'X'+bank()[:-1],b'X'+bank()+b'JUNK'+b'\0'*4):
            with self.assertRaises(ValueError): u.payload_offset(io.BytesIO(data))

    def test_bounded_scan(self):
        with self.assertRaises(ValueError): u.payload_offset(io.BytesIO(b'X'*(u.SCAN_LIMIT+1)+bank()))

    def test_copy_exclusive_and_source_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); src=root/'wrapped.bnk'; dst=root/'raw.bnk'; data=b'wrapper'+bank(); src.write_bytes(data)
            self.assertEqual(u.unwrap(src,dst),7)
            self.assertEqual(dst.read_bytes(),bank()); self.assertEqual(src.read_bytes(),data)
            with self.assertRaises(FileExistsError): u.unwrap(src,dst)
            with self.assertRaises(FileExistsError): u.unwrap(src,src)
            self.assertEqual(src.read_bytes(),data)
