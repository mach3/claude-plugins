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

    def test_a_makefile_with_a_default_rule_is_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`make deploy`\n",
                        "Makefile": "build:\n\ttrue\n.DEFAULT:\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_a_makefile_with_pattern_rules_is_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`make deploy`\n", "Makefile": "%.o: %.c\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_start_runs_server_js_without_a_script(self):
        files = {"CLAUDE.md": "`npm start` `npm run start` `pnpm run start`\n",
                 "package.json": PACKAGE}
        self.assertEqual(quotes(lint(self, files), "D1"),
                         ["npm run start", "npm start", "pnpm run start"])
        self.assertEqual(of(lint(self, dict(files, **{"server.js": "x\n"})), "D1"), [])

    def test_commands_that_succeed_without_a_script(self):
        r = lint(self, {"CLAUDE.md": "`npm run env` `yarn run env` `npm run gone --if-present`\n",
                        "package.json": PACKAGE, "node_modules/.bin/tool": "x\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_if_present_passed_on_to_the_script_does_not_count(self):
        r = lint(self, {"CLAUDE.md": "`npm run gone -- --if-present` "
                                     "`pnpm run gone --if-present`\n", "package.json": PACKAGE})
        self.assertEqual(quotes(r, "D1"), ["npm run gone -- --if-present",
                                           "pnpm run gone --if-present"])

    def test_yarn_and_bun_run_installed_binaries(self):
        commands = "`yarn run tool` `bun run tool` `yarn run top` `yarn run gone` `bun run gone`\n"
        r = lint(self, {"pkg/CLAUDE.md": commands + "`pnpm run tool` `npm run tool`\n",
                        "pkg/package.json": PACKAGE, "pkg/node_modules/.bin/tool": "x\n",
                        "node_modules/.bin/top": "x\n"})
        self.assertEqual(quotes(r, "D1"), ["bun run gone", "npm run tool", "pnpm run tool",
                                           "yarn run gone"])

    def test_yarn_and_bun_are_not_judged_before_an_install(self):
        r = lint(self, {"CLAUDE.md": "`yarn run gone` `bun run gone`\n", "package.json": PACKAGE})
        self.assertEqual(of(r, "D1"), [])

    def test_make_in_another_directory(self):
        r = lint(self, {"CLAUDE.md": "`make -C web build` `make --directory=web build` "
                                     "`make build -C web` `make -Cweb gone` "
                                     "`make --directory web root` `make root -C web` "
                                     "`make -C nowhere x`\n",
                        "Makefile": "root:\n\ttrue\n", "web/Makefile": "build:\n\ttrue\n"})
        self.assertEqual(quotes(r, "D1"), ["make --directory web root", "make -Cweb gone",
                                           "make root -C web"])

    def test_a_nested_file_may_mean_its_own_or_a_parent_makefile(self):
        r = lint(self, {"web/CLAUDE.md": "`make build` `make root` `make gone` "
                                         "`make -C ../api serve` `make -C ../api lost` "
                                         "`make -C api missing`\n",
                        "Makefile": "root:\n\ttrue\n", "web/Makefile": "build:\n\ttrue\n",
                        "api/Makefile": "serve:\n\ttrue\n"})
        self.assertEqual(quotes(r, "D1"), ["make -C ../api lost", "make -C api missing",
                                           "make gone"])
        [gone] = [f for f in of(r, "D1") if f["locations"][0]["quote"] == "make gone"]
        self.assertIn("web/makefile, makefile", gone["evidence"].lower())

    def test_a_make_directory_may_start_from_any_parent_of_the_file(self):
        r = lint(self, {"a/b/CLAUDE.md": "`make -C infra apply` `make -C infra gone`\n",
                        "a/infra/Makefile": "apply:\n\ttrue\n", "infra/Makefile": "x:\n\ttrue\n"})
        self.assertEqual(quotes(r, "D1"), ["make -C infra gone"])

    def test_make_with_options_that_decide_the_makefile_or_target_is_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`make deploy -f ops.mk` `make deploy -fops.mk` "
                                     "`make -f ops.mk deploy` `make deploy --file=ops.mk` "
                                     "`make deploy -kC web` `make -C . -C . deploy` "
                                     "`make -j 4 deploy` `make deploy --dir=web`\n",
                        "Makefile": "build:\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_make_shell_syntax_is_not_a_target(self):
        r = lint(self, {"CLAUDE.md": "```sh\nmake -C web  # build the app\n"
                                     "make build # not make -C web app\n"
                                     "make -C web \\\n  app\nmake -C web &\n"
                                     "make -C web MSG=\"hello world\" app\n"
                                     "make -C web V=$(git describe --tags) app\n"
                                     "make build CMD=\"git -C web status\"\n```\n",
                        "Makefile": "build:\n\ttrue\n", "web/Makefile": "app:\n\ttrue\n"})
        self.assertEqual(of(r, "D1"), [])

    def test_make_directories_that_redact_alike_still_give_a_report(self):
        r = lint(self, {"CLAUDE.md": "`make -C sk-frontend-app x` `make -C sk-backend-app x`\n",
                        "sk-frontend-app/GNUmakefile": "a:\n\ttrue\n",
                        "sk-backend-app/Makefile": "a:\n\ttrue\n"})
        self.assertEqual(quotes(r, "D1"), ["make -C <redacted> x"])

    def test_a_makefile_that_is_not_utf8_is_not_judged(self):
        r = lint(self, {"web/CLAUDE.md": "`make flash`\n", "Makefile": "build:\n\ttrue\n",
                        "web/Makefile": b"# \x83\x8f\nflash:\n\ttrue\n"})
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

    def test_a_token_with_an_ellipsis_is_not_judged(self):
        r = lint(self, {"CLAUDE.md": "`docs/set...` `docs/set...,` `docs/gone.md#...` "
                                     "`docs/.../set`\n",
                        "docs/install.md": "x\n"})
        self.assertEqual(of(r, "D2"), [])

    def test_punctuation_and_a_fragment_are_not_part_of_the_path(self):
        r = lint(self, {"CLAUDE.md": "`docs/set.` `docs/lost).` `docs/gone.md#<section>` "
                                     "`docs/two..` `docs/comma,`\n",
                        "docs/install.md": "x\n"})
        self.assertEqual(quotes(r, "D2"), ["docs/comma", "docs/gone.md", "docs/lost",
                                           "docs/set", "docs/two"])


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
