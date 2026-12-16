#!/usr/bin/env python3
"""Deploy the built index.html to its Cloudflare Worker.

Runs in CI after the frontend build, so a daily refresh publishes the shell
without a manual dashboard upload. The token comes from the GitHub Actions
secret CLOUDFLARE_API_TOKEN; when it is absent the step is a no-op so a fork
or a repo without the secret still builds fine.
"""
import argparse
import json
import os
import sys
import urllib.request

ACCOUNT = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "e8476e94c1e383c231c04178570834cc")
WORKERS = {"marketing": "marketing-jobs", "bapm": "ba-pm-jobs", "ai": "ai-jobs"}
BOUNDARY = "----career-site-deploy"


def _part(name, filename, ctype, data):
    head = ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
            'Content-Type: %s\r\n\r\n' % (BOUNDARY, name, filename, ctype))
    return head.encode() + data + b"\r\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", required=True)
    ap.add_argument("--html", default="index.html")
    a = ap.parse_args()

    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        print("deploy: CLOUDFLARE_API_TOKEN not set; skipping")
        return 0
    if not os.path.exists(a.html):
        print("deploy: %s missing; skipping" % a.html)
        return 1

    name = WORKERS.get(a.site, a.site)
    html = open(a.html, encoding="utf-8").read()
    js = ("const HTML = " + json.dumps(html) + ";\n"
          "export default {\n"
          "  async fetch() {\n"
          "    return new Response(HTML, { headers: { 'content-type': 'text/html; charset=utf-8',"
          " 'cache-control': 'public, max-age=300' } });\n"
          "  }\n"
          "};\n")
    meta = json.dumps({"main_module": "worker.js", "compatibility_date": "2026-12-01"})
    body = _part("metadata", "", "application/json", meta.encode())
    body += _part("worker.js", "worker.js", "application/javascript+module", js.encode())
    body += ("--%s--\r\n" % BOUNDARY).encode()

    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/accounts/%s/workers/scripts/%s" % (ACCOUNT, name),
        data=body,
        method="PUT",
        headers={"Authorization": "Bearer %s" % token,
                 "Content-Type": "multipart/form-data; boundary=%s" % BOUNDARY})
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            payload = json.loads(resp.read())
    except Exception as exc:
        print("deploy: request failed for %s: %s" % (name, exc))
        return 1
    if not payload.get("success"):
        print("deploy: failed for %s: %s" % (name, payload.get("errors")))
        return 1
    print("deploy: %s updated (%d bytes)" % (name, len(html)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
