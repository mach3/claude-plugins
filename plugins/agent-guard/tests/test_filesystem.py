"""rm -r / find -delete checks, with HOME and the working directory fixed."""
import os
import unittest
from unittest import mock

from helpers import decide

HOME = "/Users/tester"
CWD = "/Users/tester/works/app"


class FilesystemTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"HOME": HOME})
        patcher.start()
        self.addCleanup(patcher.stop)

    def assertDecisions(self, expected, commands, cwd=CWD):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command, cwd), expected)

    def test_deny_broad_targets(self):
        self.assertDecisions("deny", [
            "rm -rf /", "rm -rf /*", "rm -r /usr", "rm -rf ~", "rm -rf ~/", "rm -rf ~/*", "rm -rf $HOME",
            'rm -rf "${HOME}/"', "rm -rf ~/works", "rm -rf ~/Library", "rm -rf /Users", "rm -rf .",
            "rm -rf ./", "rm -rf *", "rm -rf ./*", "rm -rf ..", "rm -rf ../..", "rm -fr .",
            "rm -R -f .", "rm --recursive --force .", "rm --recur .", "rm -rf -- .",
            "rm -rf /Volumes/Backup", "rm --no-preserve-root -rf /", "sudo rm -rf /",
            "rm -rf dist ~", 'bash -c "rm -rf ~"', "cd .. && rm -rf *",
            "find / -name '*.log' -delete", "find ~ -type f -exec rm {} +", "find /Users -delete",
            "find .. -delete", "find .. -name x -exec rm -rf {} +", "rm -rf ~/D*", "rm -rf /us*", "rm -rf .*",
            "# cleanup\nrm -rf ~", "rm -rf \\\n  ~", "nice -n 10 rm -rf ~", "exec -a x rm -rf ~",
            "rm -rf ~ 2>/dev/null",
        ])

    def test_ask_unresolvable_targets(self):
        self.assertDecisions("ask", [
            "rm -rf $BUILD_DIR/", 'rm -rf "$TARGET"', "rm -rf $(cat dirs.txt)", "rm -rf ~other",
            "ls | xargs rm -rf", "pushd /tmp && rm -rf .",
        ])

    def test_allow_scoped_deletions(self):
        self.assertDecisions("allow", [
            "rm file.txt", "rm -f *.log", "rm *", "rm -rf node_modules", "rm -rf ./dist", "rm -rf build/*",
            "rm -rf /tmp/agent-guard-x", "rm -rf ~/.cache/foo", "rm -rf ~/works/app/dist",
            "rm -rf /Users/tester/works/other/tmp", "rm -rf -- -weird-name",
            "find . -name '*.pyc' -delete", "find . -name node_modules -type d -exec rm -rf {} +",
            "find src -name '*.orig' -exec rm {} \\;", "find / -name '*.log'",
            "ls | xargs rm", "rm -rf build-*", "rm -rf tmp-*/", "rm -rf dist 2>/dev/null",
        ])

    def test_original_working_directory_is_protected(self):
        self.assertDecisions("deny", [
            "cd .. && rm -rf app", "cd src && rm -rf ../../app", "cd .. && find app -delete",
        ])
        self.assertDecisions("ask", ["pushd .. && rm -rf app", "pushd /tmp && rm -rf build"])
        self.assertDecisions("allow", ["cd .. && rm -rf other-app", "cd src && rm -rf build"])

    def test_find_in_home_child_repo(self):
        # Even when the working directory is directly under home, deleting inside it with find is allowed
        self.assertDecisions("allow", ["find . -name '*.pyc' -delete"], cwd="/Users/tester/knowledge-base")
        self.assertDecisions("deny", ["rm -rf ."], cwd="/Users/tester/knowledge-base")

    def test_leading_double_slash(self):
        # POSIX normpath keeps a leading "//", but it means "/" to the kernel
        self.assertDecisions("deny", [
            "rm -rf //", "rm -rf //Users", "rm -rf //Users/tester", "rm -rf ///usr",
            "cd //Users/tester/works && rm -rf app",
        ])
        self.assertDecisions("allow", ["rm -rf //tmp/agent-guard-x"])


if __name__ == "__main__":
    unittest.main()
