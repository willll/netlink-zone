"""Test of ../docker.sh with a stand-in for docker, which prints what it is asked to do."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'docker.sh'


class Docker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.at = Path(tmp.name).resolve()
        for folder in 'bin', 'my discs', 'lib [1996]', 'fix':
            (self.at / folder).mkdir()
        for file in "my discs/A, 'B' (Japan).zip", 'my discs/Doom (JP).cue', 'fix/v0.3.SSP':
            (self.at / file).touch()
        (self.at / 'bin/docker').write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        (self.at / 'bin/docker').chmod(0o755)

    def run_it(self, *args):
        env = {**os.environ, 'PATH': f'{self.at}/bin:' + os.environ['PATH']}
        env.pop('IMAGE', None)
        r = subprocess.run([SCRIPT, *args], cwd=self.at, env=env, capture_output=True, text=True)
        return r.returncode, r.stdout.split('\n'), r.stderr

    def test_seganet(self):
        code, out, err = self.run_it("my discs/A, 'B' (Japan).zip", 'lib [1996]', 'my discs/copy', '83')
        self.assertEqual((code, err), (0, ''))
        for mount in (f'{SCRIPT.parents[1]}:/zone:ro', f'{self.at}/my discs:/disc:ro', f'{self.at}/lib [1996]:/library:ro',
                      f'{self.at}/my discs:/out'):
            self.assertIn(mount, out)
        self.assertEqual(out[-6:-2], ['--inside', "A, 'B' (Japan).zip", 'copy', '83'])
        self.assertFalse(any(':/fix' in x for x in out))

    def test_doom(self):
        code, out, err = self.run_it('my discs/Doom (JP).cue', 'lib [1996]', 'copy', '91', 'fix/v0.3.SSP')
        self.assertEqual((code, err), (0, ''))
        self.assertIn(f'{self.at}/fix:/fix:ro', out)
        self.assertEqual(out[-7:-2], ['--inside', 'Doom (JP).cue', 'copy', '91', 'v0.3.SSP'])

    def test_refusals(self):
        disc, doom, lib = "my discs/A, 'B' (Japan).zip", 'my discs/Doom (JP).cue', 'lib [1996]'
        for args, says in (((), 'DISC'), ((disc, lib, 'copy', '80'), 'DISC'), ((disc, lib, 'copy', '91'), 'DISC'),
                           ((disc, lib, 'copy', '91', 'fix/v0.3.SSP'), 'unpack'), (('none.zip', lib, 'copy', '83'), 'no such file'),
                           ((doom, lib, 'copy', '91', 'none.SSP'), 'no such file'), ((disc, lib, 'fix', '83'), 'exists already'),
                           ((disc, 'none', 'copy', '83'), 'none'), ((disc, lib, 'none/copy', '83'), 'none')):
            code, out, err = self.run_it(*args)
            self.assertNotEqual(code, 0, args)
            self.assertIn(says, err)
            self.assertEqual(out, [''], args)  # docker was not started


if __name__ == '__main__':
    unittest.main()
