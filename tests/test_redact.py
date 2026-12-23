import time
import unittest

from retrobrief.redact import redact


class RedactTest(unittest.TestCase):
    def test_removes_api_keys(self):
        out = redact("token=sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789 done")
        self.assertNotIn("abcdefghijklmnop", out)
        self.assertIn("[REDACTED]", out)
        self.assertIn("done", out)

    def test_removes_github_and_aws_keys(self):
        out = redact("ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 AKIAABCDEFGHIJKLMNOP")
        self.assertNotIn("ghp_ABCD", out)
        self.assertNotIn("AKIAABCD", out)

    def test_removes_bearer_tokens(self):
        out = redact("Authorization: Bearer abc.def.ghi123456789")
        self.assertNotIn("abc.def.ghi123456789", out)

    def test_removes_secret_assignments(self):
        out = redact("GLM_API_KEY=12345abcdef.xyz\npassword: hunter2hunter2")
        self.assertNotIn("12345abcdef", out)
        self.assertNotIn("hunter2hunter2", out)
        self.assertIn("GLM_API_KEY=", out)

    def test_removes_emails(self):
        self.assertEqual(redact("mail me at someone@example.com"), "mail me at [EMAIL]")

    def test_removes_private_key_blocks(self):
        text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----"
        self.assertEqual(redact(text), "[REDACTED PRIVATE KEY]")

    def test_leaves_plain_text_alone(self):
        text = "Run npm test and fix the login handler."
        self.assertEqual(redact(text), text)

    def test_removes_json_style_secrets(self):
        out = redact('{"apiKey": "abcd1234efgh", "name": "app"}')
        self.assertNotIn("abcd1234efgh", out)
        self.assertIn('"name": "app"', out)

    def test_removes_quoted_values_with_spaces(self):
        out = redact('password = "correct horse battery"')
        self.assertNotIn("horse", out)

    def test_removes_url_credentials(self):
        out = redact("postgres://admin:hunter22@localhost:5432/db")
        self.assertNotIn("hunter22", out)
        self.assertIn("localhost:5432/db", out)

    def test_removes_basic_auth_and_mysql_passwords(self):
        out = redact("Authorization: Basic dXNlcjpwYXNzd29yZA== ; mysql -u root -pSECRET123 db")
        self.assertNotIn("dXNlcjpwYXNzd29yZA", out)
        self.assertNotIn("SECRET123", out)

    def test_removes_more_token_formats(self):
        text = (
            "sk_live_abcdefghijklmnop1234 npm_abcdefghijklmnopqrstuvwxyz0123456789 "
            "hf_abcdefghijklmnopqrstuvwxyz012345 "
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"
        )
        out = redact(text)
        for leaked in ("sk_live_abc", "npm_abc", "hf_abc", "eyJhbGci"):
            self.assertNotIn(leaked, out)

    def test_removes_private_keys_cut_off_before_the_end(self):
        out = redact("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk")
        self.assertNotIn("b3BlbnNzaC1rZXk", out)

    def test_leaves_common_commands_alone(self):
        text = "mkdir -p src/app && git log -p && find . -print"
        self.assertEqual(redact(text), text)


# Invented values. The token formats are joined from pieces, so secret scanners don't take them for real ones.
VALUE = "Zx81kQvT93mLpR7wBn42"
LONG = VALUE * 3
HEX = "0123456789abcdef" * 4


class MoreSecretsTest(unittest.TestCase):
    """Shapes that used to get through. Each one: what it is, and a line that holds the secret."""

    def assert_hidden(self, cases: dict[str, tuple[str, str]]) -> None:
        for name, (line, secret) in cases.items():
            with self.subTest(name):
                out = redact(f"before {line}\nafter")
                self.assertNotIn(secret, out)
                self.assertIn("[REDACTED]", out)
                self.assertTrue(out.startswith("before ") and out.endswith("\nafter"), out)

    def test_passwords_in_commands(self):
        self.assert_hidden({
            "curl -u": (f"curl -u bob:{VALUE} https://api.example.com", VALUE),
            "curl -u, quoted": ("curl -u 'bob:correct horse' https://api.example.com", "horse"),
            "curl -u, attached": (f"curl -ubob:{VALUE} https://api.example.com", VALUE),
            "curl -su": (f"curl -su bob:{VALUE} https://api.example.com", VALUE),
            "curl --user": (f"curl https://api.example.com --user bob:{VALUE}", VALUE),
            "curl, key as the user": (f"curl -u {VALUE}: https://api.example.com", VALUE),
            "curl over two lines": (f"curl https://api.example.com \\\n  -u bob:{VALUE}", VALUE),
            "curl cookie": (f"curl -b 'sid={VALUE}' https://example.com", VALUE),
            "--password value": (f"createuser --password {VALUE} bob", VALUE),
            "--password, only letters": ("createuser --password letmein bob", "letmein"),
            "--password, quoted": ("createuser --password 'correct horse' bob", "horse"),
            "--db-password=": (f"deploy --db-password={VALUE}", VALUE),
            "--token": (f"deploy --token {VALUE} --prod", VALUE),
            "--api-key": (f"deploy --api-key {VALUE}", VALUE),
            "--passphrase": (f"gpg --passphrase {VALUE} -d file", VALUE),
            "sshpass": (f"sshpass -p {VALUE} ssh bob@host", VALUE),
            "docker login": (f"docker login -u bob -p {VALUE} registry.example.com", VALUE),
            "redis-cli": (f"redis-cli -h host -a {VALUE} ping", VALUE),
        })

    def test_tokens_with_a_known_start(self):
        self.assert_hidden({name: (f"uses {token} here", token[-16:]) for name, token in {
            "GitLab": "glpat" + "-" + VALUE,
            "GitLab deploy": "gldt" + "-" + VALUE,
            "SendGrid": "SG" + "." + VALUE + "ab." + LONG[:43],
            "Twilio": "SK" + HEX[:32],
            "Stripe webhook": "whsec" + "_" + LONG[:32],
            "Google OAuth secret": "GOCSPX" + "-" + LONG[:28],
            "Google OAuth token": "ya29" + "." + LONG,
            "Supabase access token": "sbp" + "_" + HEX[:40],
            "Supabase secret key": "sb_secret" + "_" + LONG[:31],
            "Shopify": "shpat" + "_" + HEX[:32],
            "DigitalOcean": "dop_v1" + "_" + HEX,
            "PyPI": "pypi" + "-" + LONG,
            "Telegram bot": "123456789" + ":AA" + LONG[:33],
            "Linear": "lin_api" + "_" + LONG[:40],
            "Notion": "ntn" + "_" + LONG[:46],
            "Sentry": "sntrys" + "_" + LONG,
            "AWS temporary key": "ASIA" + "ABCDEFGHIJKLMNOP",
        }.items()})

    def test_webhook_addresses(self):
        self.assert_hidden({
            "Slack": (f"post to https://hooks.slack.com/services/T000/B000/{VALUE} now", VALUE),
            "Discord": (f"post to https://discord.com/api/webhooks/1234/{VALUE} now", VALUE),
            "Zapier": (f"post to https://hooks.zapier.com/hooks/catch/1234/{VALUE}/ now", VALUE),
        })
        self.assertIn("hooks.slack.com", redact(f"https://hooks.slack.com/services/T000/B000/{VALUE}"))

    def test_headers_and_cookies(self):
        self.assert_hidden({
            "Cookie": (f"Cookie: theme=dark; sid={VALUE}", VALUE),
            "Set-Cookie": (f"Set-Cookie: sid={VALUE}; Path=/; HttpOnly", VALUE),
            "Cookie, as JSON": (f'{{"cookie": "sid={VALUE}"}}', VALUE),
            "Authorization without a scheme": (f"Authorization: {VALUE}", VALUE),
            "Authorization: token": (f"Authorization: token {VALUE}", VALUE),
            "Bearer, only letters": ("Authorization: Bearer abcdefghijkl", "abcdefghijkl"),
        })

    def test_settings_and_addresses(self):
        self.assert_hidden({
            "ENCRYPTION_KEY": (f"ENCRYPTION_KEY={VALUE}", VALUE),
            "DB_PASS": (f"DB_PASS={VALUE}", VALUE),
            "passphrase": (f"passphrase: {VALUE}", VALUE),
            "no user name": (f"redis://:{VALUE}@localhost:6379", VALUE),
            "@ in the password": ("postgres://admin:hunter@22x@localhost:5432/db", "22x"),
            "key in an address": (f"GET https://api.example.com/v1?q=1&key={VALUE}", VALUE),
            "signature in an address": (f"GET https://files.example.com/a.png?X-Amz-Signature={HEX}", HEX),
            "in a sentence": ("the password is Hunter22! for the test user", "Hunter22"),
        })

    def test_leaves_useful_text_alone(self):
        for text in (
            "Set --password-stdin and pipe the value in.",
            "Run deploy --token $DEPLOY_TOKEN --prod",
            'curl -u "$API_USER:$API_PASS" https://api.example.com',
            "curl --user-agent Mozilla https://example.com",
            "curl -sS -o out.json https://example.com/users",
            "The password is required, and the token is missing.",
            "Raise --max-tokens 4096 and rerun.",
            "Basic settings and basic functionality still work.",
            "The bearer authentication middleware runs first.",
            "The cookie: set it once, then reload.",
            "Use global-navigation-component-name for the menu.",
            "SKILL.md and SKUs stay as they are.",
            "http://localhost:3000/orders?page=2&sort=key",
            "git commit -m 'Add the key icon' && git push -u origin main",
            "Commit 0123456789abcdef0123456789abcdef01234567 fixed it.",
            "PRIMARY_KEY=id",
            'SORT_KEY = "last-name"',
            'SPAN_KEY = create_key("current-span-2")',
        ):
            with self.subTest(text):
                self.assertEqual(redact(text), text)

    def test_long_text_stays_fast(self):
        started = time.perf_counter()
        for text in ("curl " * 20_000, "curl -" * 15_000, "a-" * 50_000, "--password " * 10_000, "cookie: " * 12_000,
                     "https://" * 12_000, "x_" * 50_000, "authorization: " * 7_000, "SG." * 30_000):
            redact(text)
        self.assertLess(time.perf_counter() - started, 5)


if __name__ == "__main__":
    unittest.main()
