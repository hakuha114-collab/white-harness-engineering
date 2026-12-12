"""Policy classification is symmetric and limited to the supplied changed lines."""

import unittest

from runtime.change_scope import classify


class ChangeScopeTests(unittest.TestCase):
    def check_both(self, path, line, *expected):
        for previous, current in [([], [line]), ([line], [])]:
            with self.subTest(path=path, removed=previous, added=current):
                self.assertEqual(set(expected), classify(path, previous, current))

    def test_address_and_host_boundaries(self):
        for path, line in [
            ("ocr/downloader.py", "if not ipaddress.ip_address(host).is_global:"),
            ("ocr/downloader.py", "if ip_obj.is_private or ip_obj.is_loopback:"),
            ("ocr.py", "ensure_public_ip(address)"),
            ("Ocr.java", "if (addr.isSiteLocalAddress() || addr.isLoopbackAddress()) {"),
            ("fetch.go", "if !ip.IsGlobalUnicast() || ip.IsPrivate() {"),
            ("fetch.ts", "if (!isAllowedDomain(host)) throw Error();"),
            ("api.ts", "if (hostname.endsWith('.internal')) {"),
            ("acl.py", "if ip in allowed_networks:"),
            ("net.go", 'if host == "localhost" {'),
            ("nginx.conf", "deny 10.0.0.0/8;"),
            ("app.yaml", "allowed-hosts: [internal.local]"),
            ("config.toml", 'trusted_domains = ["example.net"]'),
            ("app.json", '{"ipWhitelist": []}'),
            (".env.local", "OCR_DOWNLOAD_PUBLIC_IP_ONLY=true"),
            ("app.py", 'os.getenv("ALLOW_PRIVATE_NETWORKS")'),
        ]:
            self.check_both(path, line, "network")

    def test_address_guards_and_log_messages(self):
        for line in [
            "if ip != '127.0.0.1':",
            "if host not in permitted:",
            "if (req.ip !== '127.0.0.1') return res.sendStatus(403);",
            "if req.ip in blocked: deny()",
        ]:
            self.check_both("src/api.py", line, "network")
        for line in [
            "logger.info('ip=%s', ip)",
            "console.log(req.ip === '127.0.0.1');",
            "if req.ip: logger.info(req.ip)",
            "if (req.ip) { console.log(req.ip); }",
            'log.Printf("ip=%s", ip.IsPrivate())',
        ]:
            self.check_both("src/api.py", line)

    def test_lan_and_loopback_listener_changes(self):
        for line in [
            "app.listen(8300, '127.0.0.1')",
            "uvicorn.run(app, host='0.0.0.0', port=8300)",
            'server.bind(("::1", port))',
            'http.ListenAndServe("localhost:8300", handler)',
            'server.address=127.0.0.1',
            'listen 127.0.0.1:8300',
            'HOST="localhost"',
            'uvicorn main:app --host 0.0.0.0',
        ]:
            self.check_both("src/server.py", line, "network")
        for line in [
            "client.get('http://127.0.0.1:8300')", "logger.info('listen 127.0.0.1:8300')",
            "api_url = 'http://localhost:8300'", "socket.connect(('127.0.0.1', 8300))",
            "reason = 'app.listen(8300, 127.0.0.1)'",
        ]:
            self.check_both("src/client.py", line)

    def test_ignore_task_metadata_and_patch_proposals(self):
        for path in [".harness/a.py", "src/.harness/features/task/state.json", r"app\.harness\copy.ts",
                     "proposal.patch", "changes/access.diff", "proposed.PATCH"]:
            self.check_both(path, "requireAuth()")
        self.check_both("src/harness/api.py", "requireAuth()", "auth")
        self.check_both("src/a.patch.py", "requireAuth()", "auth")

    def test_origin_policy(self):
        for path, line in [
            ("app.ts", "app.use(cors({origin: '*'}))"),
            ("app.ts", "if (event.origin !== window.location.origin) return;"),
            ("app.js", "response.setHeader('Access-Control-Allow-Origin', '*')"),
            ("Api.java", '@CrossOrigin(origins = "*")'),
            ("Security.java", 'registry.addMapping("/**").allowedOrigins("*");'),
            ("api.go", "CheckOrigin: func(r *http.Request) bool { return true },"),
            ("settings.py", "CSRF_TRUSTED_ORIGINS = []"),
            ("server.py", "app.add_middleware(CORSMiddleware, allow_credentials=True)"),
            ("app.yml", "cors-enabled: false"),
            ("web.js", "if (!isSameOrigin(url)) return false"),
        ]:
            self.check_both(path, line, "origin")

    def test_authentication_and_token_enforcement(self):
        for path, line in [
            ("api.py", "@login_required"),
            ("auth.py", "if not token: raise Unauthorized()"),
            ("auth.py", 'jwt.decode(token, secret, options={"verify_signature":False})'),
            ("Auth.java", '.requestMatchers("/admin").permitAll()'),
            ("Auth.java", '@PreAuthorize("hasRole(ADMIN)")'),
            ("api.ts", "app.use(authMiddleware)"),
            ("api.go", "if !verifyToken(token) {"),
            ("api.go", 'if r.Header.Get("Authorization") == "" {'),
            ("auth.toml", "auth-required = false"),
            (".env", "JWT_VERIFY=true"),
        ]:
            self.check_both(path, line, "auth")

    def test_file_scope(self):
        for path, line in [
            ("store.py", "if file.owner_id != user.id:"),
            ("serve.go", "if !canDownloadFile(user, file) {"),
            ("Files.java", "if (!canAccessFile(user, file)) {"),
            ("storage.ts", 'const opts = { ACL: "public-read" };'),
            ("api.py", "path = safe_join(root, filename)"),
            ("storage.yaml", "allowed_extensions: [png, jpg]"),
            ("config.toml", 'upload_root = "/data/upload"'),
            (".env", "ALLOW_ANONYMOUS_DOWNLOAD=true"),
        ]:
            self.check_both(path, line, "files")

    def test_unrelated_activity(self):
        for line in [
            'logger.info("ip", ip.is_private)', 'print("127.0.0.1")', 'console.log(req.ip)',
            'url = "https://10.0.0.1/upload"', 'remote_ip = request.client.host',
            'return requests.get(url, headers={"Authorization":token})',
            'if token: headers["Authorization"] = "Bearer " + token',
            'fetch(url, { headers: {Authorization: `Bearer ${token}`} })',
            'client.DefaultRequestHeaders.Authorization = value;',
            'uploadFile(data)', 'return download_file(file_id)', 'download_url = get_url(file)',
            'request.files["upload"].save(path)', 'file = await upload(data)', 'if (!file) return;',
            'for token in tokens:', 'myCorset = 1', 'oauthentication = True', 'authenticatedUsersCount += 1',
            '# check_token()', '// permitAll()', '/* allow_private_ips = true */',
            'text = "if ip.is_private or cors or requireAuth()"', 'x = 1 # ALLOW_PRIVATE_IPS',
        ]:
            self.check_both("src/api.py", line)

    def test_ignore_documentation_examples_and_test_paths(self):
        for path in ["tests/a.py", "src/test/java/Config.java", "src/ConfigTest.java", "app.spec.ts",
                     "test_acl.py", "api_test.go", "docs/app.yml", ".env.example", "guide.md",
                     "examples/example.py", r"src\__tests__\acl.js"]:
            self.check_both(path, "requireAuth()")
        self.assertEqual(set(), classify("server.py", [], ['"""', 'requireAuth()', '"""']))

    def test_formatting_and_replacement(self):
        self.assertEqual(set(), classify("s.py", ["  ALLOWED_HOSTS = ['local']  # old"],
                                         ['ALLOWED_HOSTS=["local"] # new']))
        self.assertEqual(set(), classify("s.py", ["verify_token(token)"], ["verify_token( token )", "x = 1"]))
        self.assertEqual({"network"}, classify("s.py", ["ALLOWED_HOSTS=['local']"], ["ALLOWED_HOSTS=['*']"]))
        self.assertEqual({"files", "auth"}, classify("s.py", ["requireAuth()"], ["check_file_access()"]))
