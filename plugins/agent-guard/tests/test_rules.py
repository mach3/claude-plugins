"""Tests for the declarative rules (other than git). They do not depend on git state, so cwd can be a temp dir."""
import json
import os
import tempfile
import unittest

from helpers import decide
from agent_guard.config import Config, ConfigError, load_config

# A directory below the temp dir: on Linux the temp dir is /tmp, a top-level directory the filesystem rules
# treat as too broad to delete from
_TMP = tempfile.TemporaryDirectory(prefix="agent-guard-")
CWD = os.path.realpath(_TMP.name)


class RuleTestCase(unittest.TestCase):
    def assertDecisions(self, expected, commands, config=None):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command, CWD, config), expected)


class AllowTest(RuleTestCase):
    def test_everyday_commands_pass(self):
        self.assertDecisions("allow", [
            "ls -la", "pnpm test", "npm install", "pnpm run build", "git log --oneline",
            "git reset --soft HEAD~1", "git branch -d merged", "git clean -n", "git tag v1.0.0",
            "gh pr view 1", "gh pr list --state open", "gh issue view 3", "gh api repos/o/r/pulls",
            "chmod 644 README.md", "chown me file", "kill 1234",
            "wrangler dev", "wrangler d1 execute db --local --command 'DROP TABLE t'",
            "wrangler d1 execute db --remote --command 'SELECT * FROM t'",
            "wrangler d1 migrations apply db --local", "wrangler kv key delete k --local",
            "wrangler deploy --dry-run", "npx wrangler types",
            "kubectl get pods", "kubectl delete pod x --dry-run=client", "helm list",
            "terraform plan", "terraform init", "aws s3 ls", "aws s3 cp a s3://b/a",
            "gcloud config list", "psql -c 'SELECT 1'", "psql -f migrate.sql", "mysql -e 'DELETE FROM t WHERE id = 1'",
            "prisma migrate dev", "prisma db push", "supabase db reset",
            "docker ps", "docker system prune", "docker compose down",
            "vercel", "vercel deploy", "firebase emulators:start", "npm publish --dry-run",
            "redis-cli GET key", "echo 'kubectl delete ns prod'",
        ])


class AskTest(RuleTestCase):
    def test_git_local_destructive(self):
        self.assertDecisions("ask", [
            "git reset --hard", "git -C /tmp reset --hard origin/main", "git branch -D feat",
            "git branch --delete --force feat", "git clean -fd", "git tag -d v1",
            "git stash clear", "git checkout .", "git checkout -- .", "git checkout -- '*'", "git checkout :/",
            "git restore .", "git restore -- .", "git restore --worktree --staged .", "git restore -SW .",
        ])

    def test_git_discard_scoped_or_unstage_passes(self):
        self.assertDecisions("allow", [
            "git stash", "git stash pop", "git stash drop", "git checkout feat/x", "git checkout -b feat/y",
            "git checkout -- src/a.ts", "git restore src/a.ts", "git restore --staged .", "git restore -S .",
        ])

    def test_github(self):
        self.assertDecisions("ask", [
            "gh pr create --fill", "gh pr comment 1 -b hi", "gh pr review 1 --approve", "gh pr edit 1",
            "gh pr close 1", "gh pr ready 1", "gh issue create -t x", "gh issue comment 1 -b x",
            "gh issue edit 1", "gh issue close 1", "gh release delete v1", "gh secret set TOKEN",
            "gh api -X POST repos/o/r/issues", "gh api --method=DELETE repos/o/r", "gh api -XPATCH x",
        ])

    def test_system(self):
        self.assertDecisions("ask", [
            "sudo ls", "sudo -u root whoami", "doas reboot-check", "killall node", "pkill -f vite",
            "chown -R me:staff .", "chmod -R 777 public", "launchctl unload x.plist", "crontab -r",
        ])

    def test_cloudflare(self):
        self.assertDecisions("ask", [
            "wrangler delete", "wrangler d1 delete db", "wrangler kv namespace delete --binding X",
            "wrangler kv key delete k", "wrangler kv key delete k --remote", "wrangler kv bulk delete keys.json",
            "wrangler r2 bucket delete b", "wrangler r2 object delete b/k", "wrangler secret delete KEY",
            "wrangler queues delete q", "wrangler queues purge q", "wrangler vectorize delete idx",
            "wrangler hyperdrive delete id", "wrangler workflows delete wf", "wrangler pages project delete p",
            "wrangler pages deployment delete id", "wrangler d1 time-travel restore db --bookmark b",
            "wrangler d1 execute db --remote --command 'DROP TABLE t'",
            "wrangler d1 execute db --command='DELETE FROM users'",
            "wrangler d1 migrations apply db --remote", "wrangler d1 migrations apply db",
            "wrangler secret bulk secrets.json",
            # Through a package runner
            "npx wrangler delete", "npx wrangler@4 d1 delete db", "pnpm wrangler queues delete q",
            "pnpm exec wrangler r2 bucket delete b", "pnpm --filter api exec wrangler delete",
            "yarn dlx wrangler delete", "bunx wrangler delete", "npm exec wrangler delete",
            "./node_modules/.bin/wrangler delete",
        ])

    def test_kubernetes_terraform_cloud(self):
        self.assertDecisions("ask", [
            "kubectl delete pod x", "kubectl -n prod delete deploy api", "kubectl drain node-1",
            "kubectl replace --force -f x.yaml", "helm uninstall api",
            "terraform destroy", "terraform apply", "terraform apply -auto-approve", "tofu destroy",
            "terraform state rm aws_s3_bucket.b", "terraform force-unlock 123", "terraform workspace delete dev",
            "aws ec2 terminate-instances --instance-ids i-1", "aws s3api delete-bucket --bucket b",
            "aws s3 rm s3://b --recursive", "aws s3 rb s3://b", "aws s3 sync . s3://b --delete",
            "aws --profile prod rds delete-db-instance --db-instance-identifier x",
            "gcloud compute instances delete vm", "gcloud projects delete p", "gcloud storage rm -r gs://b",
            "gsutil -m rm -r gs://b", "gsutil rb gs://b",
        ])

    def test_database(self):
        self.assertDecisions("ask", [
            "psql -c 'DROP TABLE users'", "psql $DATABASE_URL -c 'truncate users'",
            "psql -c 'DELETE FROM users'", "psql -c 'UPDATE users SET admin = true'",
            'mysql -e "DROP DATABASE app"', "dropdb app", "mysqladmin drop app",
            "mongosh --eval 'db.dropDatabase()'", "mongosh --eval 'db.users.deleteMany({})'",
            "redis-cli FLUSHALL", "redis-cli -n 1 flushdb",
            "prisma migrate reset", "npx prisma migrate reset --force", "pnpm prisma db push --accept-data-loss",
            "supabase db reset --linked", "rails db:drop", "bin/rails db:reset", "bundle exec rake db:drop",
        ])

    def test_docker_paas(self):
        self.assertDecisions("ask", [
            "docker system prune -a", "docker system prune --volumes", "docker volume rm data",
            "docker volume prune", "docker compose down -v", "docker-compose down --volumes",
            "vercel rm my-app", "vercel env rm KEY production", "firebase firestore:delete --all-collections",
            "supabase projects delete ref", "supabase functions delete fn", "fly apps destroy app",
            "heroku apps:destroy app",
        ])

    def test_deploy_and_publish(self):
        self.assertDecisions("ask", [
            "wrangler deploy", "npx wrangler deploy --env production", "wrangler versions deploy",
            "wrangler pages deploy dist", "wrangler rollback", "wrangler secret put KEY",
            "vercel --prod", "vercel deploy --prod", "vercel promote url", "netlify deploy --prod",
            "firebase deploy", "firebase deploy --only hosting", "fly deploy", "gcloud run deploy api",
            "kubectl apply -f k8s/", "helm upgrade api ./chart", "supabase db push", "prisma migrate deploy",
            "npm publish", "pnpm publish", "yarn npm publish", "cargo publish", "gem push x.gem",
            "twine upload dist/*", "uv publish",
        ])

    def test_nested_and_wrapped(self):
        self.assertDecisions("ask", [
            'bash -c "wrangler delete"', "echo y | wrangler delete", "timeout 60 terraform destroy",
            "FOO=1 kubectl delete pod x", "nohup terraform apply", "eval 'gh pr merge-check; gh pr create'",
            "find . -name '*.log' -exec gh pr comment 1 -b x {} +",
            "echo $(wrangler delete)", "x=`wrangler delete`",
        ])


class SecurityReviewTest(RuleTestCase):
    """Bypasses found by the security review."""

    def test_gh_api_implicit_post_and_graphql(self):
        self.assertDecisions("ask", [
            "gh api repos/o/r/issues -f title=x", "gh api repos/o/r/labels -F name=bug",
            "gh api repos/o/r/issues --input body.json",
            "gh api graphql -f query='mutation { addComment(input: {}) { clientMutationId } }'",
        ])
        self.assertDecisions("deny", [
            "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
            "gh api graphql -F query=@merge.graphql -f q='mutation{deleteRef(input:{}){clientMutationId}}'",
            "gh api -X PUT repos/o/r/pulls/1/merge",
        ])
        self.assertDecisions("allow", [
            "gh api graphql -f query='query { viewer { login } }'",
            "gh api -X GET search/issues -f q=bug", "gh api repos/o/r/pulls --paginate",
        ])

    def test_dynamic_head_with_guarded_command(self):
        self.assertDecisions("ask", ["$X rm -rf ~", "$RUNNER wrangler delete", "${PREFIX} terraform destroy"])
        self.assertDecisions("allow", ["$EDITOR README.md", "$PAGER log.txt"])

    def test_find_exec_and_xargs_through_shells(self):
        self.assertDecisions("deny", [
            "find . -exec sh -c 'rm -rf ~' \\;", "ls | xargs bash -c 'gh pr merge 1'",
            "find . -exec sudo rm -rf / \\;", "echo 1 | xargs -I{} eval 'gh pr merge {}'",
        ])
        self.assertDecisions("ask", ["ls | xargs sh -c 'wrangler delete'"])

    def test_rm_and_find_option_forms(self):
        self.assertDecisions("deny", [
            "rm --r --force /", "rm --rec /", "rm --no-pres -r /", "rm --n -r /",
            "find -f / -delete", "find -D tree / -delete", "find -O3 / -delete", "find -L -H / -delete",
        ])
        self.assertDecisions("allow", ["rm --dir emptydir", "find -L . -name '*.tmp' -delete"])


class SecurityReview2Test(RuleTestCase):
    """Bypasses and false positives found by the second security review."""

    def test_control_flow_keywords(self):
        self.assertDecisions("deny", [
            "if [ -d x ]; then gh pr merge 12 --squash; fi", "{ rm -rf ~; } 2>&1", "! rm -rf ~",
            "for d in a b; do rm -rf ~; done", "while true; do gh pr merge 1; done",
        ])
        self.assertDecisions("ask", [
            "for b in a b; do git branch -D \"$b\"; done",
            "if git diff --quiet; then echo ok; else git reset --hard; fi",
            "until false; do git clean -fdx; done",
        ])

    def test_env_and_secret_runners(self):
        self.assertDecisions("ask", [
            "direnv exec . terraform destroy", "dotenv -e .env.production -- wrangler deploy",
            "op run -- npm publish", "doppler run -- wrangler delete", "aws-vault exec prod -- terraform apply",
            "mise exec -- wrangler delete", "caffeinate -i terraform apply",
        ])
        self.assertDecisions("deny", ["stdbuf -oL rm -rf ~", "stdbuf -o L rm -rf ~", "setsid rm -rf ~"])

    def test_heredoc_into_wrapped_shell(self):
        self.assertDecisions("deny", [
            "env FOO=1 bash <<'EOF'\nrm -rf ~\nEOF", "timeout 60 bash <<'EOF'\ngh pr merge 1\nEOF",
            "cat <<'EOF' | sudo bash\ngh pr merge 1\nEOF", "cat <<EOF | env X=1 sh\nrm -rf ~\nEOF",
        ])
        self.assertDecisions("allow", ["cat <<'EOF' | grep x\nrm -rf ~\nEOF", "cat <<'EOF' || true\nrm -rf ~\nEOF"])

    def test_xargs_option_forms(self):
        self.assertDecisions("ask", [
            "ls | xargs --max-args 1 rm -rf", "ls | xargs -i rm -rf {}", "ls | xargs -l rm -rf",
            "ls | xargs -n 1 -P 4 rm -rf",
        ])

    def test_catalog_gaps(self):
        self.assertDecisions("ask", ["rails db:drop:all", "bin/rails db:migrate:reset", "npm publish --dry-run=false"])
        self.assertDecisions("deny", [
            "fish -c 'rm -rf ~'", "gh api -X DELETE repos/o/r/git/refs/heads/main",
            "gh api -X PATCH repos/o/r/git/refs/heads/main -F sha=abc -F force=true",
        ])

    def test_harmless_git_overrides_pass(self):
        self.assertDecisions("allow", [
            "GIT_EDITOR=true git rebase --continue", "GIT_PAGER=cat git log", "GIT_SEQUENCE_EDITOR=: git rebase -i x",
            "git -c commit.gpgsign=false commit -m x", "git -c core.pager=cat log", "export GIT_PAGER=cat",
        ])
        self.assertDecisions("ask", [
            "GIT_DIR=/other/.git git status", "git -c alias.st=status st", "git -c include.path=/tmp/x status",
            "git -c core.pager=cat push",
        ])


class CommandValuedSettingsTest(RuleTestCase):
    """Settings whose value git or the environment runs as a command (third security review)."""

    def test_dangerous_values_are_analyzed(self):
        self.assertDecisions("deny", [
            'GIT_PAGER="rm -rf ~" git log', 'git -c core.pager="gh pr merge 1" log',
            'export GIT_SSH_COMMAND="rm -rf ~"; git fetch', 'EDITOR="rm -rf ~" git commit',
            'git -c credential.helper="!gh pr merge 1" fetch', 'git -c diff.external="rm -rf ~" diff',
        ])

    def test_harmless_values_pass(self):
        self.assertDecisions("allow", [
            "GIT_EDITOR=true git rebase --continue", "GIT_SEQUENCE_EDITOR=: git rebase -i HEAD~2",
            'GIT_SEQUENCE_EDITOR="sed -i s/pick/fixup/" git rebase -i HEAD~3', "git -c core.pager=cat log",
            "git -c credential.helper=osxkeychain fetch", "git -c commit.gpgsign=false commit -m x",
        ])

    def test_unknown_config_keys_ask(self):
        self.assertDecisions("ask", [
            "git -c core.hookspath=/tmp/h commit -m x", "git --config-env=core.pager=X log",
            "git -c protocol.allow=always status",
        ])

    def test_heredoc_piped_through_several_stages(self):
        self.assertDecisions("deny", ["cat <<EOF | tee x | sh\nrm -rf ~\nEOF"])


class DenyTest(RuleTestCase):
    def test_deny(self):
        self.assertDecisions("deny", [
            "gh pr merge 1", "gh pr merge --squash --auto 1", "gh repo delete o/r --yes",
            "mkfs.ext4 /dev/sdb1", "newfs_apfs /dev/disk4", "diskutil eraseDisk APFS X disk4",
            "diskutil apfs deleteContainer disk4", "dd if=/dev/zero of=/dev/disk4 bs=1m",
            "shutdown -h now", "sudo reboot",
        ])

    def test_deny_beats_ask(self):
        # When one command line has both ask and deny, deny wins
        self.assertDecisions("deny", ["gh pr create --fill && gh pr merge 1", "sudo gh pr merge 1"])


class ConfigTest(RuleTestCase):
    def test_disabled_categories(self):
        config = Config(disabled=["deploy", "github"])
        self.assertDecisions("allow", ["wrangler deploy", "gh pr create", "gh pr merge 1"], config)
        self.assertDecisions("ask", ["wrangler delete", "terraform apply"], config)

    def test_disable_filesystem_and_system(self):
        config = Config(disabled=["filesystem", "system"])
        self.assertDecisions("allow", ["rm -rf /", "sudo ls"], config)

    def test_load_config_from_env(self):
        config = load_config({
            "CLAUDE_PLUGIN_OPTION_PROTECTED_BRANCHES": "develop, release",
            "CLAUDE_PLUGIN_OPTION_DISABLED_CATEGORIES": "deploy,docker",
        })
        self.assertEqual(config.protected, {"develop", "release"})
        self.assertEqual(config.disabled, {"deploy", "docker"})

    def test_trust_own_issues_and_prs_option(self):
        key = "CLAUDE_PLUGIN_OPTION_TRUST_OWN_ISSUES_AND_PRS"
        for raw in ["true", "1", "yes", "on", " TRUE ", "On"]:
            with self.subTest(raw=raw):
                config = load_config({key: raw})
                self.assertTrue(config.trust_own_issues_and_prs)
                self.assertIsNone(config.trust_own_issues_and_prs_unrecognized)
        for env in [{}, {key: ""}, {key: "false"}, {key: "0"}, {key: "no"}, {key: " OFF "}]:
            with self.subTest(env=env):
                config = load_config(env)
                self.assertFalse(config.trust_own_issues_and_prs)
                self.assertIsNone(config.trust_own_issues_and_prs_unrecognized)
        config = load_config({key: "enabled"})
        self.assertFalse(config.trust_own_issues_and_prs)
        self.assertEqual(config.trust_own_issues_and_prs_unrecognized, "enabled")

    def _rules_file(self, content):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))
        self.addCleanup(os.remove, path)
        return path

    def test_extra_rules(self):
        path = self._rules_file([
            {"id": "custom.deploy-script", "decision": "ask", "command": "make", "args": ["deploy-prod"],
             "reason": "production deploy"},
            {"id": "custom.ban", "category": "team", "decision": "deny", "command": ["ansible-playbook"],
             "flags": [["--limit"]], "reason": "not allowed"},
        ])
        config = load_config({"CLAUDE_PLUGIN_OPTION_EXTRA_RULES": path})
        self.assertDecisions("ask", ["make deploy-prod"], config)
        self.assertDecisions("deny", ["ansible-playbook site.yml --limit prod"], config)
        self.assertDecisions("allow", ["make test", "ansible-playbook site.yml"], config)

    def test_invalid_extra_rules(self):
        for content in ["{", {"id": "x"}, [{"id": "x", "decision": "allow", "command": "a", "reason": "r"}],
                        [{"id": "x", "decision": "ask", "command": "a", "reason": "r", "typo": 1}]]:
            with self.subTest(content=content):
                with self.assertRaises(ConfigError):
                    load_config({"CLAUDE_PLUGIN_OPTION_EXTRA_RULES": self._rules_file(content)})
        with self.assertRaises(ConfigError):
            load_config({"CLAUDE_PLUGIN_OPTION_EXTRA_RULES": "/no/such/file.json"})


if __name__ == "__main__":
    unittest.main()
