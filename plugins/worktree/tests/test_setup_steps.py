import os
import tempfile
import unittest

from helpers import git, run_json, script, write

SCRIPT = script("skills", "setup", "scripts", "setup_steps.py")


class SetupStepsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.realpath(tmp.name)
        git(self.repo, "init", "-q")

    def track(self, files):
        for rel, text in files.items():
            write(os.path.join(self.repo, rel), text)
        git(self.repo, "add", *files)

    def steps(self):
        return run_json(self, SCRIPT, cwd=self.repo)["steps"]

    def commands(self):
        return {s["trigger"]: s["command"] for s in self.steps()}

    def test_each_lockfile_maps_to_its_command_entered_with_cd(self):
        self.track({
            "a/pnpm-lock.yaml": "", "b/package-lock.json": "", "c/bun.lock": "",
            "d/bun.lockb": "", "e/uv.lock": "", "f/poetry.lock": "", "g/Pipfile.lock": "",
            "h/Gemfile.lock": "", "i/composer.lock": "", ".gitmodules": "",
        })
        r = self.repo
        self.assertEqual(self.commands(), {
            "a/pnpm-lock.yaml": "cd %s/a && pnpm install --frozen-lockfile" % r,
            "b/package-lock.json": "cd %s/b && npm ci" % r,
            "c/bun.lock": "cd %s/c && bun install --frozen-lockfile" % r,
            "d/bun.lockb": "cd %s/d && bun install --frozen-lockfile" % r,
            "e/uv.lock": "cd %s/e && uv sync --frozen" % r,
            "f/poetry.lock": "cd %s/f && poetry install" % r,
            "g/Pipfile.lock": "cd %s/g && pipenv sync" % r,
            "h/Gemfile.lock": "cd %s/h && bundle install" % r,
            "i/composer.lock": "cd %s/i && composer install" % r,
            ".gitmodules": "git -C %s submodule update --init --recursive" % r,
        })

    def test_root_step_is_bare_and_a_directory_with_a_space_is_quoted(self):
        self.track({"package-lock.json": "", "my app/package-lock.json": ""})
        self.assertEqual(self.commands(), {
            "package-lock.json": "npm ci",
            "my app/package-lock.json": "cd '%s/my app' && npm ci" % self.repo})

    def test_yarn_berry_and_classic_by_header(self):
        self.track({"berry/yarn.lock": "__metadata:\n  version: 8\n",
                    "classic/yarn.lock": "# yarn lockfile v1\n"})
        self.assertEqual(self.commands(), {
            "berry/yarn.lock": "cd %s/berry && yarn install --immutable" % self.repo,
            "classic/yarn.lock": "cd %s/classic && yarn install --frozen-lockfile" % self.repo})

    def test_nested_lockfiles_and_shared_directories(self):
        self.track({"pnpm-lock.yaml": "", "package-lock.json": "",
                    "examples/demo/package-lock.json": ""})
        nested = {s["trigger"]: s["nested"] for s in self.steps()}
        self.assertEqual(nested, {"pnpm-lock.yaml": False, "package-lock.json": False,
                                  "examples/demo/package-lock.json": True})

    def test_untracked_lockfile_is_not_reported_but_root_envrc_is(self):
        self.track({"sub/mise.toml": ""})
        write(os.path.join(self.repo, "package-lock.json"), "")
        write(os.path.join(self.repo, ".envrc"), "")
        self.assertEqual(self.steps(), [
            {"dir": ".", "trigger": ".envrc", "command": "direnv allow %s" % self.repo,
             "nested": False},
            {"dir": "sub", "trigger": "sub/mise.toml",
             "command": "mise trust %s/sub/mise.toml" % self.repo, "nested": False},
        ])


if __name__ == "__main__":
    unittest.main()
