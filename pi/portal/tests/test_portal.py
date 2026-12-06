"""The welcome page: placeholders rendered by install.sh's sed, and the openNDS Continue link
built by its script (run under node when available). Stdlib:  python3 -m unittest discover -s pi/portal/tests"""
import json
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(os.path.dirname(HERE), "welcome.html")


class Portal(unittest.TestCase):
    def test_placeholders(self):
        html = open(PAGE).read()
        for p in ("@LXMF@", "@PAGES@", "@BUILT@"):
            self.assertIn(p, html)
        out = subprocess.run(["sed", "-e", "s/@LXMF@/0f1e2d3c/g", "-e", "s/@PAGES@/9f00aa/g", "-e", "s/@BUILT@/2026-10-26/", PAGE],
                             capture_output=True, text=True, check=True).stdout
        for p in ("@LXMF@", "@PAGES@", "@BUILT@"):
            self.assertNotIn(p, out)
        self.assertIn("<code>0f1e2d3c</code>", out)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_continue_link(self):
        js = open(PAGE).read().split("<script>")[1].split("</script>")[0]
        cases = {
            "tok=abc&redir=http%3A%2F%2Fexample.com%2F&gatewayaddress=192.168.1.1%3A2050&authdir=opennds_auth":
                "http://192.168.1.1:2050/opennds_auth/?tok=abc&redir=http%3A%2F%2Fexample.com%2F",
            "tok=t1&authaction=http%3A%2F%2F192.168.1.1%3A2050%2Fopennds_auth%2F":
                "http://192.168.1.1:2050/opennds_auth/?tok=t1",
            "gatewayaddress=192.168.1.1%3A2050": None,
            "": None,
        }
        prog = js + "\nconst out = {};\n" + "".join(
            f"out[{json.dumps(q)}] = module.exports.authUrl(new URLSearchParams({json.dumps(q)}));\n" for q in cases) + \
            "console.log(JSON.stringify(out));"
        res = json.loads(subprocess.run(["node", "-e", "var module = {exports: {}};\n" + prog], capture_output=True, text=True,
                                        check=True).stdout)
        for q, want in cases.items():
            self.assertEqual(res[q], want, q)


if __name__ == "__main__":
    unittest.main()
