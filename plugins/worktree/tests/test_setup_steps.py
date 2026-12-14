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

    def test_each_lockfile_maps_to_its_command(self):
        cases = {
            "pnpm-lock.yaml": "pnpm install --frozen-lockfile",
            "package-lock.json": "npm ci",
            "bun.lock": "bun install --frozen-lockfile",
            "bun.lockb": "bun install --frozen-lockfile",
            "uv.lock": "uv sync --frozen",
            "poetry.lock": "poetry install",
            "Pipfile.lock": "pipenv sync",
            "Gemfile.lock": "bundle install",
            "composer.lock": "composer install",
            ".gitmodules": "git submodule update --init --recursive",
        }
        self.track(dict.fromkeys(cases, ""))
        self.assertEqual(self.commands(), cases)

    def test_yarn_berry_and_classic_by_header(self):
        for header, command in (("__metadata:\n  version: 8\n", "yarn install --immutable"),
                                ("# yarn lockfile v1\n", "yarn install --frozen-lockfile")):
            with self.subTest(command=command):
                self.track({"yarn.lock": header})
                self.assertEqual(self.commands(), {"yarn.lock": command})

    def test_a_step_is_only_trigger_and_command(self):
        self.track({"package-lock.json": ""})
        self.assertEqual(self.steps(), [{"trigger": "package-lock.json", "command": "npm ci"}])

    def test_env_tools_and_submodules_come_before_installs(self):
        self.track({"Gemfile.lock": "", "bun.lock": "", ".gitmodules": ""})
        write(os.path.join(self.repo, "mise.toml"), "")
        write(os.path.join(self.repo, ".envrc"), "")
        self.assertEqual([s["trigger"] for s in self.steps()],
                         [".envrc", "mise.toml", ".gitmodules", "bun.lock", "Gemfile.lock"])

    def test_only_the_root_counts(self):
        self.track({"frontend/pnpm-lock.yaml": "", "backend/uv.lock": "", "sub/mise.toml": ""})
        self.assertEqual(self.steps(), [])

    def test_untracked_lockfile_is_not_reported_but_root_env_tools_are(self):
        write(os.path.join(self.repo, "package-lock.json"), "")
        write(os.path.join(self.repo, ".envrc"), "")
        write(os.path.join(self.repo, ".mise.toml"), "")
        write(os.path.join(self.repo, "mise.toml"), "")
        self.assertEqual(self.commands(), {".envrc": "direnv allow .",
                                           ".mise.toml": "mise trust .mise.toml",
                                           "mise.toml": "mise trust mise.toml"})


if __name__ == "__main__":
    unittest.main()
