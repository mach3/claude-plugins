import unittest

from helpers import of, quotes
from helpers import lint_report as lint

PACKAGE = '{"scripts": {"build": "x", "test": "x"}}'


class D1Test(unittest.TestCase):
    def test_missing_script_and_target_are_errors(self):
        r = lint(self, {
            "CLAUDE.md": "Run `npm run test:unit` and `make deploy`.\n",
            "package.json": PACKAGE, "Makefile": "build:\n\ttrue\n",
        })
        self.assertEqual(quotes(r, "D1"), ["make deploy", "npm run test:unit"])
        self.assertTrue(all(f["severity"] == "error" for f in of(r, "D1")))

    def test_the_nearest_package_json_counts(self):
        r = lint(self, {"pkg/CLAUDE.md": "`pnpm run lint`\n", "pkg/package.json": PACKAGE,
                        "package.json": '{"scripts": {"lint": "x"}}'})
        self.assertEqual(quotes(r, "D1"), ["pnpm run lint"])

    def test_clean(self):
        r = lint(self, {
            "CLAUDE.md": "`npm run build` `npm test` `make build`\n"
                         "```bash\ncd fe\nyarn dev\nyarn run missing\n```\n"
                         "`pnpm --filter web build` `pnpm vitest` `bun run src/index.ts`\n",
            "package.json": PACKAGE, "Makefile": "build: dep\n\ttrue\nX := 1\n",
        })
        self.assertEqual(of(r, "D1"), [])

    def test_nothing_to_check_against(self):
        r = lint(self, {"CLAUDE.md": "`npm run build` `make all`\n",
                        "Makefile": "include common.mk\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_a_makefile_with_variable_targets_is_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`make server`\n",
                        "Makefile": "BINS := server cli\n$(BINS):\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_commands_after_cd_are_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`cd web && npm run dev`\n\n```console\n$ cd web\n"
                                     "$ npm run start:web\n```\n",
                        "package.json": PACKAGE, "web/package.json": "{}"})
        self.assertEqual(of(r, "D1"), [])

    def test_subshells_trailing_cds_and_workspaces_are_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`(cd web && npm run build)` `npm run build -w web`\n"
                                     "`make DEBUG=1 build`\n\n```bash\nnpm ci && cd web\n"
                                     "npm run dev\n```\n",
                        "package.json": PACKAGE, "Makefile": "build:\n\ttrue\n",
                        "web/package.json": "{}"})
        self.assertEqual(of(r, "D1"), [])

    def test_paths_after_cd_are_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`cd web && cat src/main.ts`\n", "src/app.ts": "x\n"})
        self.assertEqual(of(r, "D2"), [])

    def test_a_memory_file_that_opens_with_a_rule_is_still_read(self):
        r = lint(self, {"CLAUDE.md": "---\nRun `npm run gone`.\n", "package.json": PACKAGE})
        self.assertEqual(quotes(r, "D1"), ["npm run gone"])

    def test_placeholders_are_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`npm run <script>` `make <target>` `npm run ...` "
                                     "`npm run {name}`\n",
                        "package.json": PACKAGE, "Makefile": "build:\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_a_makefile_with_pattern_rules_is_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`make deploy`\n", "Makefile": "%.o: %.c\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])


class D2Test(unittest.TestCase):
    def test_missing_path_under_a_known_directory_is_a_warning(self):
        r = lint(self, {"CLAUDE.md": "See `docs/setup.md`.\n", "docs/install.md": "x\n"})
        self.assertEqual(quotes(r, "D2"), ["docs/setup.md"])
        self.assertEqual(of(r, "D2")[0]["severity"], "warning")

    def test_clean(self):
        r = lint(self, {
            "CLAUDE.md": "`docs/install.md` `./docs/install.md` `src/app.ts` "
                         "`@cloudflare/vite-plugin` `feature/story` `docs/*.md` "
                         "`https://x.io/a/b` `/usr/bin/env`\n",
            ".claude/skills/a/SKILL.md": "`scripts/run.py`\n",
            ".claude/skills/a/scripts/run.py": "x\n",
            "docs/install.md": "x\n",
        })
        self.assertEqual(of(r, "D2"), [])


class D3Test(unittest.TestCase):
    def test_a_named_manager_and_another_package_are_not_judged(self):
        r = lint(self, {"CLAUDE.md": "Use `pnpm`, never `npm` or `yarn`. `npm --prefix sub ci`\n",
                        "pnpm-lock.yaml": "x\n"})
        self.assertEqual(of(r, "D3"), [])

    def test_a_watch_flag_is_not_a_workspace(self):
        r = lint(self, {"CLAUDE.md": "`npm test -- -w` `yarn tsc -w` `npm -w pkg ci`\n",
                        "pnpm-lock.yaml": "x\n"})
        self.assertEqual(quotes(r, "D3"), ["npm test -- -w", "yarn tsc -w"])

    def test_a_one_word_command_in_a_block_is_judged(self):
        r = lint(self, {"CLAUDE.md": "```sh\nyarn\n```\n", "pnpm-lock.yaml": "x\n"})
        self.assertEqual(quotes(r, "D3"), ["yarn"])

    def test_other_manager_is_a_warning(self):
        r = lint(self, {"CLAUDE.md": "`npm install`\n", "pnpm-lock.yaml": "x\n"})
        self.assertEqual(quotes(r, "D3"), ["npm install"])
        self.assertEqual(of(r, "D3")[0]["severity"], "warning")

    def test_package_manager_field_without_a_lockfile(self):
        r = lint(self, {"CLAUDE.md": "`yarn add x`\n", "package.json": '{"packageManager": "pnpm@9"}'})
        self.assertEqual(quotes(r, "D3"), ["yarn add x"])

    def test_clean(self):
        r = lint(self, {"CLAUDE.md": "`pnpm install` `npm install -g x` `npx tsc` "
                                     "`npm i --global pnpm`\n",
                        "pnpm-lock.yaml": "x\n"})
        self.assertEqual(of(r, "D3"), [])

    def test_two_lockfiles_decide_nothing(self):
        r = lint(self, {"CLAUDE.md": "`npm install`\n", "pnpm-lock.yaml": "x\n", "yarn.lock": "x\n"})
        self.assertEqual(of(r, "D3"), [])


if __name__ == "__main__":
    unittest.main()
