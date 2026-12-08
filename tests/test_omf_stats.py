import collections
import os
import tempfile
import unittest
from unittest.mock import patch

from omf import web


def text_mode_tail(path, line_count):
    '''What the omfStats page showed before reading logs backward: the file read in text mode, last lines kept.'''
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        return [line.rstrip('\n') for line in collections.deque(f, maxlen=line_count)]


class TailLogTests(unittest.TestCase):
    def test_tail_matches_reading_the_whole_file(self):
        block = 64 * 1024
        cases = {
            'normal': b''.join(b'10.0.0.%d - - "GET / HTTP/1.1" 200 5\n' % (i % 250) for i in range(20000)),
            'empty': b'',
            'blank lines': b'\n\na\n\n',
            'no trailing newline': b'first\n' * 3000 + b'last',
            'very long lines': b''.join(b'x' * (100 * 1024 + i) + b'\n' for i in range(8)),
            'CRLF': b'crlf line\r\n' * 30000,
            'CR only': b'cr line\r' * 30000,
            'invalid UTF-8': b'bad \xff\xfe \xc3\x28 \xe2\x82 ok \xe2\x82\xac\n' * 20000,
            'CRLF split at a block edge': b'head\n' + b'before\r' + b'\n' + b'y' * (block - 2) + b'\n',
            'euro sign split at a block edge': b'head\n' + b'\xe2' + b'\x82\xac' + b'y' * (block - 3) + b'\n',
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'omf.access.log')
            for name, data in cases.items():
                with open(path, 'wb') as f:
                    f.write(data)
                for line_count in (1, 2, 250, 1000):
                    with self.subTest(name=name, line_count=line_count):
                        self.assertEqual(web._read_last_lines(path, line_count), text_mode_tail(path, line_count))
            with patch.object(web, '_omfDir', tmp):
                info = web._tail_log_file('omf.access.log', 250)
                self.assertEqual((info['lines'], info['size'], info['error']), (text_mode_tail(path, 250), len(data), None))
                self.assertEqual(web._tail_log_file('omf.error.log', 250)['error'], 'Log file not found.')


if __name__ == '__main__':
    unittest.main()
