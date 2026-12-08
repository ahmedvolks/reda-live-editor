#!/usr/bin/env python3
import base64
import json
import mimetypes
import os
import posixpath
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FILE = "/var/www/html/elfanara.com/website/index.html"
LAST_SITE_ROOT = {"value": ""}
APP_NAME = "Reda Live Editor"
ADS_FILE = os.path.join(HERE, "ads.json")
ADMIN_TOKEN = os.environ.get("REDA_EDITOR_ADMIN_TOKEN", "")

INJECT_SCRIPT = r"""
<script id="__live_editor_inject__">
(function(){
  function applyHTML(html) {
    try {
      var doc = new DOMParser().parseFromString(html, 'text/html');
      var myBase = document.querySelector('base[data-live-base]');
      var myScript = document.getElementById('__live_editor_inject__');
      var newHeadNodes = [];
      Array.from(doc.head.childNodes).forEach(function(n){
        if (n.nodeType===1 && n.id==='__live_editor_inject__') return;
        if (n.nodeType===1 && n.tagName && n.tagName.toLowerCase()==='base' && n.hasAttribute('data-live-base')) return;
        newHeadNodes.push(document.importNode(n, true));
      });
      Array.from(document.head.childNodes).forEach(function(n){
        if (n === myBase || n === myScript) return;
        if (n.nodeType===1 && n.id==='__live_editor_inject__') return;
        if (n.nodeType===1 && n.tagName && n.tagName.toLowerCase()==='base' && n.hasAttribute('data-live-base')) return;
        document.head.removeChild(n);
      });
      newHeadNodes.forEach(function(n){ document.head.appendChild(n); });

      Array.from(document.body.attributes).forEach(function(a){ document.body.removeAttribute(a.name); });
      Array.from(doc.body.attributes).forEach(function(a){ document.body.setAttribute(a.name, a.value); });
      document.body.innerHTML = doc.body.innerHTML;

      Array.from(document.documentElement.attributes).forEach(function(a){
        if (a.name === 'lang' || a.name === 'class' || a.name === 'dir' || a.name === 'style') document.documentElement.removeAttribute(a.name);
      });
      Array.from(doc.documentElement.attributes).forEach(function(a){ document.documentElement.setAttribute(a.name, a.value); });

      if (doc.title) document.title = doc.title;

      // re-execute scripts in body (innerHTML doesn't execute them)
      Array.from(document.body.querySelectorAll('script')).forEach(function(old){
        var s = document.createElement('script');
        Array.from(old.attributes).forEach(function(a){ s.setAttribute(a.name, a.value); });
        if (!old.src) s.textContent = old.textContent;
        old.parentNode.replaceChild(s, old);
      });
      // re-execute scripts that ended up in head (imported nodes don't execute)
      Array.from(document.head.querySelectorAll('script')).forEach(function(old){
        var s = document.createElement('script');
        Array.from(old.attributes).forEach(function(a){ s.setAttribute(a.name, a.value); });
        if (!old.src) s.textContent = old.textContent;
        old.parentNode.replaceChild(s, old);
      });
    } catch(e) {
      console.error('Live editor update failed', e);
    }
  }

  window.addEventListener('message', function(ev){
    var d = ev.data;
    if (!d || d.type !== 'live-update') return;
    if (typeof d.html === 'string') applyHTML(d.html);
  });
  try { parent.postMessage({type:'live-preview-ready'}, '*'); } catch(e) {}
})();
</script>
"""


def safe_join(root, req_path):
    req_path = posixpath.normpath("/" + req_path).lstrip("/")
    path = os.path.join(root, *req_path.split("/")) if req_path else root
    rp = os.path.realpath(path)
    rr = os.path.realpath(root)
    if rp != rr and not rp.startswith(rr + os.sep):
        return None
    return rp


def b64_encode(s):
    return base64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def b64_decode(s):
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii")).decode("utf-8")


def guess_site_root(file_path):
    # Walk up from file's dir; prefer a dir that contains 'assets' sibling when file is in a common subdir
    d = os.path.dirname(os.path.abspath(file_path))
    cur = d
    best = d
    while True:
        base = os.path.basename(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        # common web subdirs
        if base.lower() in ("website", "public", "dist", "build", "src", "www", "html"):
            if os.path.isdir(os.path.join(parent, "assets")) or os.path.isdir(os.path.join(parent, "api")) or os.path.isdir(os.path.join(parent, "erp")):
                best = parent
                break
            best = parent
        if os.path.isdir(os.path.join(cur, "assets")):
            best = cur
        if parent in ("/", "/var", "/var/www", "/home"):
            break
        cur = parent
    return best


def rewrite_root_relative_urls(html, site_root_b64):
    # Rewrite root-relative URLs (starting with /) to resolve through /s/<site_root_b64>/...
    prefix = f"/s/{site_root_b64}/"

    def repl_attr(m):
        attr_eq = m.group(1)
        quote = m.group(2)
        url = m.group(3)
        if url.startswith('//'):
            return m.group(0)
        if url.startswith('/'):
            if url.startswith('/a/') or url.startswith('/s/') or url.startswith('/preview') or url.startswith('/api/') or url.startswith('/file?'):
                return m.group(0)
            return attr_eq + quote + prefix + url.lstrip('/') + quote
        return m.group(0)

    pattern = re.compile(r'''(\b(?:src|href|action|poster|data-src|data-href)\s*=\s*)(["'])(/[^"']*)\2''', re.IGNORECASE)
    html = pattern.sub(repl_attr, html)

    def repl_css(m):
        quote = m.group(1) or ''
        url = m.group(2).strip()
        if url.startswith('//') or url.startswith('data:') or url.startswith('http:') or url.startswith('https:'):
            return m.group(0)
        if url.startswith('/'):
            if url.startswith('/a/') or url.startswith('/s/'):
                return m.group(0)
            return 'url(' + quote + prefix + url.lstrip('/') + quote + ')'
        return m.group(0)

    html = re.sub(r'''url\(\s*(["']?)(/[^"')]+)\1\s*\)''', repl_css, html, flags=re.IGNORECASE)
    return html


def inject_live(html, base_href, site_root=None):
    base_tag = f'<base data-live-base href="{base_href}">'
    if site_root:
        try:
            html = rewrite_root_relative_urls(html, b64_encode(site_root))
        except Exception:
            pass
    lower = html.lower()
    head_idx = lower.find("<head")
    if head_idx != -1:
        gt = lower.find(">", head_idx)
        if gt != -1:
            return html[:gt+1] + "\n" + base_tag + html[gt+1:] + INJECT_SCRIPT
    return base_tag + html + INJECT_SCRIPT


class Handler(BaseHTTPRequestHandler):
    server_version = "LiveEditor/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def send_bytes(self, code, data, ctype="application/octet-stream"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code, obj):
        self.send_bytes(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def read_body(self):
        n = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(n) if n > 0 else b""

    def serve_file(self, path, ctype=None):
        if not os.path.isfile(path):
            return False
        if ctype is None:
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml", "application/xml"):
            if "charset=" not in ctype:
                ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            data = f.read()
        self.send_bytes(200, data, ctype)
        return True

    def get_site_root_from_referer(self):
        ref = self.headers.get("Referer", "")
        if not ref:
            return LAST_SITE_ROOT.get("value") or ""
        try:
            u = urlsplit(ref)
            qs = parse_qs(u.query)
            if "siteRoot" in qs and qs["siteRoot"][0]:
                return os.path.abspath(qs["siteRoot"][0])
            # /a/<b64>/... referer
            if u.path.startswith("/a/"):
                rest = u.path[3:]
                b64 = rest.split("/", 1)[0]
                if b64:
                    return os.path.abspath(b64_decode(b64))
        except Exception:
            pass
        return LAST_SITE_ROOT.get("value") or ""

    def do_GET(self):
        u = urlsplit(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)

        if path == "/":
            if self.serve_file(os.path.join(HERE, "index.html"), "text/html; charset=utf-8"):
                return
            self.send_error(404)
            return

        if path == "/api/ads":
            if os.path.isfile(ADS_FILE):
                try:
                    with open(ADS_FILE, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = {"reservations": []}
            else:
                data = {"reservations": []}
            return self.send_json(200, data)

        if path == "/api/search":
            root = (qs.get("root") or [LAST_SITE_ROOT.get("value") or os.path.dirname(DEFAULT_FILE)])[0]
            q = (qs.get("q") or [""])[0]
            root = os.path.abspath(os.path.expanduser(root))
            if not q or len(q) < 2:
                return self.send_json(400, {"error": "Query must be at least 2 characters"})
            if not os.path.isdir(root):
                return self.send_json(404, {"error": "Root not found"})
            results = []
            max_results = 200
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", ".cache", "__pycache__")]
                for fn in filenames:
                    fp = os.path.join(dirpath, fn)
                    rel = os.path.relpath(fp, root)
                    try:
                        if os.path.getsize(fp) > 1024 * 1024:
                            continue
                        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                            for i, line in enumerate(f, 1):
                                if q.lower() in line.lower():
                                    results.append({"path": fp, "rel": rel, "line": i, "text": line.rstrip()[:240]})
                                    if len(results) >= max_results:
                                        return self.send_json(200, {"results": results, "truncated": True})
                    except Exception:
                        continue
            return self.send_json(200, {"results": results, "truncated": False})

        if path == "/api/list":
            target = (qs.get("path") or [LAST_SITE_ROOT.get("value") or os.path.dirname(DEFAULT_FILE)])[0]
            target = os.path.abspath(os.path.expanduser(target))
            if not os.path.isdir(target):
                return self.send_json(404, {"error": f"Directory not found: {target}"})
            try:
                entries = []
                with os.scandir(target) as it:
                    for entry in it:
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                            is_file = entry.is_file(follow_symlinks=False)
                        except OSError:
                            is_dir, is_file = False, False
                        if not is_dir and not is_file:
                            # include symlinks to dirs/files
                            try:
                                if entry.is_dir():
                                    is_dir = True
                                elif entry.is_file():
                                    is_file = True
                            except OSError:
                                pass
                        if is_dir:
                            entries.append({"name": entry.name, "path": os.path.join(target, entry.name), "type": "dir"})
                        elif is_file:
                            entries.append({"name": entry.name, "path": os.path.join(target, entry.name), "type": "file"})
                entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"].lower()))
            except Exception as e:
                return self.send_json(500, {"error": str(e)})
            parent = os.path.dirname(target)
            return self.send_json(200, {"path": target, "parent": parent if parent != target else None, "entries": entries})

        if path == "/api/open":
            target = (qs.get("path") or [DEFAULT_FILE])[0]
            target = os.path.abspath(os.path.expanduser(target))
            if not os.path.isfile(target):
                return self.send_json(404, {"error": f"File not found: {target}"})
            try:
                with open(target, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except Exception as e:
                return self.send_json(500, {"error": str(e)})
            site_root = (qs.get("siteRoot") or [""])[0].strip()
            if not site_root:
                site_root = guess_site_root(target)
            else:
                site_root = os.path.abspath(os.path.expanduser(site_root))
            LAST_SITE_ROOT["value"] = site_root
            return self.send_json(200, {
                "path": target,
                "root": os.path.dirname(target),
                "name": os.path.basename(target),
                "content": content,
                "mtime": os.path.getmtime(target),
                "siteRoot": site_root,
            })

        if path == "/preview":
            root = (qs.get("root") or [""])[0]
            name = (qs.get("file") or [""])[0]
            site_root = (qs.get("siteRoot") or [""])[0]
            if not root or not name:
                return self.send_error(400, "missing root or file")
            root = os.path.abspath(root)
            site_root_abs = os.path.abspath(site_root) if site_root else (LAST_SITE_ROOT.get("value") or guess_site_root(os.path.join(root, name)))
            if site_root_abs:
                LAST_SITE_ROOT["value"] = site_root_abs
            target = safe_join(root, name)
            if not target or not os.path.isfile(target):
                return self.send_error(404, "not found")
            try:
                with open(target, "r", encoding="utf-8", errors="replace") as f:
                    html = f.read()
            except Exception as e:
                return self.send_error(500, str(e))
            base_href = f"/a/{b64_encode(root)}/"
            out = inject_live(html, base_href, site_root=site_root_abs).encode("utf-8")
            return self.send_bytes(200, out, "text/html; charset=utf-8")

        # Asset serving for preview relative URLs: /a/<root_b64>/<relative path>
        if path.startswith("/a/"):
            rest = path[3:]
            parts = rest.split("/", 1)
            b64 = parts[0]
            rel = parts[1] if len(parts) > 1 else ""
            try:
                root = b64_decode(b64)
            except Exception:
                return self.send_error(400, "bad root")
            root = os.path.abspath(root)
            target = safe_join(root, rel)
            if not target:
                return self.send_error(403, "forbidden")
            if os.path.isdir(target):
                for idx in ("index.html", "index.htm"):
                    cand = os.path.join(target, idx)
                    if os.path.isfile(cand):
                        target = cand
                        break
            if self.serve_file(target):
                return
            # fallback: try site root for this request
            site_root = self.get_site_root_from_referer() or LAST_SITE_ROOT.get("value")
            if site_root:
                t2 = safe_join(site_root, rel)
                if t2 and self.serve_file(t2):
                    return
            return self.send_error(404, "not found")

        # Asset serving for root-relative URLs rewritten to /s/<siteRoot_b64>/<path>
        if path.startswith("/s/"):
            rest = path[3:]
            parts = rest.split("/", 1)
            b64 = parts[0]
            rel = parts[1] if len(parts) > 1 else ""
            try:
                site_root = b64_decode(b64)
            except Exception:
                return self.send_error(400, "bad root")
            site_root = os.path.abspath(site_root)
            target = safe_join(site_root, rel)
            if target and os.path.isdir(target):
                for idx in ("index.html", "index.htm"):
                    cand = os.path.join(target, idx)
                    if os.path.isfile(cand):
                        target = cand
                        break
            if target and self.serve_file(target):
                return
            # fallback: also try last file root
            ref_root = self.get_site_root_from_referer() or LAST_SITE_ROOT.get("value")
            if ref_root and ref_root != site_root:
                t2 = safe_join(ref_root, rel)
                if t2 and self.serve_file(t2):
                    return
            return self.send_error(404, "not found")

        if path == "/file":
            target = (qs.get("path") or [""])[0]
            if not target:
                return self.send_error(400, "missing path")
            target = os.path.abspath(os.path.expanduser(target))
            if not os.path.isfile(target):
                return self.send_error(404, "not found")
            if self.serve_file(target):
                return
            return self.send_error(404, "not found")

        # Editor UI static files (only known files)
        local = safe_join(HERE, path.lstrip("/"))
        if local and os.path.isfile(local) and os.path.realpath(local).startswith(os.path.realpath(HERE) + os.sep):
            if self.serve_file(local):
                return

        # Absolute/other requests (e.g. /assets/..., /erp/...) - resolve against site root
        site_root = self.get_site_root_from_referer() or LAST_SITE_ROOT.get("value")
        if site_root:
            target = safe_join(site_root, path.lstrip("/"))
            if target and os.path.isdir(target):
                for idx in ("index.html", "index.htm"):
                    cand = os.path.join(target, idx)
                    if os.path.isfile(cand):
                        target = cand
                        break
            if target and self.serve_file(target):
                return

        # Last fallback: try /var/www/html as a common root
        for fallback in ("/var/www/html/elfanara.com", "/var/www/html"):
            target = safe_join(fallback, path.lstrip("/"))
            if target and self.serve_file(target):
                return

        self.send_error(404, "Not found")

    def do_POST(self):
        u = urlsplit(self.path)
        path = unquote(u.path)
        if path == "/api/render":
            try:
                body = self.read_body()
                payload = json.loads(body.decode("utf-8"))
                target = os.path.abspath(os.path.expanduser(payload.get("path", DEFAULT_FILE)))
                content = payload.get("content", "")
                site_root = (payload.get("siteRoot") or "").strip()
                root = os.path.dirname(target)
                name = os.path.basename(target)
                site_root_abs = os.path.abspath(site_root) if site_root else (LAST_SITE_ROOT.get("value") or guess_site_root(target))
                if site_root_abs:
                    LAST_SITE_ROOT["value"] = site_root_abs
                base_href = f"/a/{b64_encode(root)}/"
                out = inject_live(content, base_href, site_root=site_root_abs)
                return self.send_bytes(200, out.encode("utf-8"), "text/html; charset=utf-8")
            except Exception as e:
                return self.send_json(500, {"error": str(e)})

        if path == "/api/ads":
            try:
                if ADMIN_TOKEN:
                    token = self.headers.get("X-Admin-Token", "")
                    if token != ADMIN_TOKEN:
                        return self.send_json(401, {"error": "Unauthorized: admin token required"})
                body = self.read_body()
                payload = json.loads(body.decode("utf-8"))
                reservations = payload.get("reservations", [])
                if not isinstance(reservations, list):
                    return self.send_json(400, {"error": "reservations must be a list"})
                cleaned = []
                for r in reservations:
                    if not isinstance(r, dict):
                        continue
                    cleaned.append({
                        "advertiser": str(r.get("advertiser", ""))[:120],
                        "contact": str(r.get("contact", ""))[:200],
                        "slot": str(r.get("slot", ""))[:120],
                        "category": str(r.get("category", ""))[:60],
                        "message": str(r.get("message", ""))[:160],
                        "start": str(r.get("start", ""))[:20],
                        "end": str(r.get("end", ""))[:20],
                    })
                with open(ADS_FILE, "w", encoding="utf-8") as f:
                    json.dump({"reservations": cleaned}, f, indent=2, ensure_ascii=False)
                return self.send_json(200, {"ok": True})
            except Exception as e:
                return self.send_json(500, {"error": str(e)})

        if path == "/api/save":
            try:
                body = self.read_body()
                payload = json.loads(body.decode("utf-8"))
                target = os.path.abspath(os.path.expanduser(payload["path"]))
                content = payload["content"]
                parent = os.path.dirname(target)
                if not os.path.isdir(parent):
                    return self.send_json(400, {"error": f"Directory not found: {parent}"})
                tmp = target + ".tmp.live-editor"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(content)
                os.replace(tmp, target)
                return self.send_json(200, {"ok": True, "path": target, "mtime": os.path.getmtime(target)})
            except Exception as e:
                return self.send_json(500, {"error": str(e)})
        self.send_error(404, "Not found")


def main():
    port = int(os.environ.get("PORT", "8765"))
    host = os.environ.get("HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Live Editor running at http://{host}:{port}")
    print(f"Default file: {DEFAULT_FILE}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
