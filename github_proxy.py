#!/usr/bin/env python3
"""GitHub Proxy Download Service - runs on port 5000"""
import os
import re
import json
import time
import hashlib
import subprocess
import threading
import requests
from flask import Flask, request, jsonify
from functools import wraps

app = Flask(__name__)

DOWNLOAD_DIR = "/downloads"
TASKS_FILE = "/opt/github-proxy/tasks.json"

def get_api_key():
    return os.environ.get("API_KEY", "")

def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        api_key = get_api_key()
        if api_key:
            key = request.headers.get("X-API-Key", "")
            if key != api_key:
                return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")

tasks = {}
tasks_lock = threading.Lock()


def gh_headers():
    headers = {"Accept": "application/vnd.github.v3+json", "User-Agent": "naikuai-dl"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"token {GITHUB_TOKEN}"
    return headers


def load_tasks():
    global tasks
    if os.path.exists(TASKS_FILE):
        try:
            with open(TASKS_FILE, "r") as f:
                tasks = json.load(f)
        except Exception:
            tasks = {}


def save_tasks():
    try:
        with open(TASKS_FILE, "w") as f:
            json.dump(tasks, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def cleanup_old_tasks():
    cutoff = time.time() - 86400
    with tasks_lock:
        to_remove = [k for k, v in tasks.items()
                     if v.get("status") in ("done", "error") and v.get("created", 0) < cutoff]
        for k in to_remove:
            del tasks[k]
        if to_remove:
            save_tasks()


def parse_github_url(url):
    url = url.strip().rstrip("/")

    m = re.match(
        r"https?://github\.com/([^/]+)/([^/]+)/releases/download/([^/]+)/(.+)", url
    )
    if m:
        return {
            "type": "release_asset",
            "owner": m.group(1),
            "repo": m.group(2),
            "tag": m.group(3),
            "filename": m.group(4),
            "download_url": url,
            "name": m.group(4),
        }

    m = re.match(r"https?://github.com/([^/]+)/([^/]+)/releases(?:/[^/]*)?$", url)
    if m:
        return {"type": "releases", "owner": m.group(1), "repo": m.group(2)}

    m = re.match(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?$", url)
    if m:
        return {"type": "repo", "owner": m.group(1), "repo": m.group(2)}

    return None


def run_download(task_id, info):
    global tasks
    dest = os.path.join(DOWNLOAD_DIR, info["filename"])

    try:
        with tasks_lock:
            tasks[task_id]["status"] = "downloading"
            tasks[task_id]["progress"] = 0
            save_tasks()

        cmd = ["wget", "-q", "--show-progress", "-O", dest, info["download_url"]]

        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )

        last_update = time.time()
        for line in proc.stdout:
            line = line.strip()
            if "%" in line:
                try:
                    pct = float(re.search(r"(\d+\.?\d*)%", line).group(1))
                    with tasks_lock:
                        tasks[task_id]["progress"] = pct
                    if time.time() - last_update > 1:
                        save_tasks()
                        last_update = time.time()
                except Exception:
                    pass

        proc.wait()

        if proc.returncode == 0 and os.path.exists(dest):
            size = os.path.getsize(dest)
            with tasks_lock:
                tasks[task_id]["status"] = "done"
                tasks[task_id]["progress"] = 100
                tasks[task_id]["size"] = size
                tasks[task_id]["dest"] = f"/dl/{info['filename']}"
                save_tasks()
        else:
            with tasks_lock:
                tasks[task_id]["status"] = "error"
                tasks[task_id]["error"] = "Download failed"
                save_tasks()

    except Exception as e:
        with tasks_lock:
            tasks[task_id]["status"] = "error"
            tasks[task_id]["error"] = str(e)
            save_tasks()


@app.route("/gh/api/search", methods=["POST"])
@require_api_key
def search_github():
    """Search GitHub for repos and return releases."""
    data = request.get_json(force=True)
    query = data.get("query", "").strip()
    if not query:
        return jsonify({"error": "Please enter a project name"}), 400

    repo = None
    url_match = re.search(r"github\.com/([^/]+/[^/]+)", query)
    if url_match:
        repo = url_match.group(1).rstrip("/").replace(".git", "")
    elif re.match(r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$", query):
        repo = query

    if repo:
        try:
            resp = requests.get(
                f"https://api.github.com/repos/{repo}/releases",
                headers=gh_headers(), timeout=15,
            )
            if resp.status_code == 403:
                return jsonify({"error": "GitHub API rate limited. Try again later or add a token."}), 429
            if resp.status_code == 404:
                return jsonify({"error": f"Repository {repo} not found"}), 404
            resp.raise_for_status()
            releases = resp.json()[:5]

            repo_resp = requests.get(
                f"https://api.github.com/repos/{repo}",
                headers=gh_headers(), timeout=10,
            )
            repo_info = repo_resp.json() if repo_resp.ok else {}

            return jsonify({
                "releases": releases,
                "repo": repo,
                "description": repo_info.get("description", ""),
                "stars": repo_info.get("stargazers_count", 0),
            })
        except requests.RequestException as e:
            return jsonify({"error": str(e)}), 502
    else:
        try:
            resp = requests.get(
                f"https://api.github.com/search/repositories?q={query}&sort=stars&per_page=5",
                headers=gh_headers(), timeout=15,
            )
            if resp.status_code == 403:
                return jsonify({"error": "GitHub API rate limited. Try again later or add a token."}), 429
            resp.raise_for_status()
            repos = resp.json().get("items", [])

            results = []
            for r in repos[:3]:
                full_name = r["full_name"]
                try:
                    rel_resp = requests.get(
                        f"https://api.github.com/repos/{full_name}/releases/latest",
                        headers=gh_headers(), timeout=10,
                    )
                    if rel_resp.status_code == 200:
                        release = rel_resp.json()
                        results.append({
                            "repo": full_name,
                            "description": r.get("description", ""),
                            "stars": r.get("stargazers_count", 0),
                            "release": release,
                        })
                    elif rel_resp.status_code == 403:
                        results.append({
                            "repo": full_name,
                            "description": r.get("description", ""),
                            "stars": r.get("stargazers_count", 0),
                        })
                except Exception as e:
                    print(f"[WARN] Failed to fetch releases for {full_name}: {e}", flush=True)
                    continue

            return jsonify({"search_results": results})
        except requests.RequestException as e:
            return jsonify({"error": str(e)}), 502

@app.route("/gh/api/resolve", methods=["POST"])
@require_api_key
def resolve_url():
    """Resolve a GitHub URL and start download."""
    data = request.get_json(force=True)
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"error": "URL is required"}), 400

    info = parse_github_url(url)
    if not info:
        return jsonify({"error": "Invalid GitHub URL"}), 400

    if info["type"] == "release_asset":
        task_id = hashlib.md5(url.encode()).hexdigest()[:12]
        with tasks_lock:
            if task_id in tasks and tasks[task_id]["status"] in ("downloading", "queued"):
                return jsonify({"error": "Already downloading", "task_id": task_id}), 409
            if task_id in tasks and tasks[task_id]["status"] == "done":
                return jsonify({
                    "status": "done", "task_id": task_id,
                    "download_url": tasks[task_id]["dest"],
                })
            tasks[task_id] = {
                "url": url, "filename": info["filename"],
                "status": "queued", "progress": 0,
                "created": time.time(), "type": "release_asset",
            }
            save_tasks()

        t = threading.Thread(target=run_download, args=(task_id, info))
        t.start()
        return jsonify({"status": "queued", "task_id": task_id})

    if info["type"] == "releases":
        try:
            api_url = f"https://api.github.com/repos/{info['owner']}/{info['repo']}/releases/latest"
            resp = requests.get(api_url, headers=gh_headers(), timeout=15)
            resp.raise_for_status()
            release = resp.json()
            assets = [
                {
                    "name": a["name"], "size": a["size"],
                    "url": a["browser_download_url"],
                    "download_count": a["download_count"],
                }
                for a in release.get("assets", [])
            ]
            return jsonify({
                "tag": release.get("tag_name"),
                "name": release.get("name"),
                "body": release.get("body", ""),
                "assets": assets,
            })
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    if info["type"] == "repo":
        try:
            api_url = f"https://api.github.com/repos/{info['owner']}/{info['repo']}"
            resp = requests.get(api_url, headers=gh_headers(), timeout=15)
            resp.raise_for_status()
            repo = resp.json()
            return jsonify({
                "name": repo.get("full_name"),
                "description": repo.get("description"),
                "stars": repo.get("stargazers_count"),
                "size": repo.get("size"),
                "zipball_url": repo.get("zipball_url"),
                "clone_url": repo.get("clone_url"),
            })
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    return jsonify({"error": "Unsupported URL type"}), 400



@app.route("/gh/api/delete", methods=["POST"])
@require_api_key
def delete_file():
    """Delete a file from downloads."""
    data = request.get_json(force=True)
    filename = data.get("filename", "").strip()
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return jsonify({"error": "Invalid filename"}), 400
    filepath = os.path.realpath(os.path.join(DOWNLOAD_DIR, filename))
    if not filepath.startswith(os.path.realpath(DOWNLOAD_DIR) + os.sep):
        return jsonify({"error": "Invalid filename"}), 400
    if not os.path.exists(filepath) or not os.path.isfile(filepath):
        return jsonify({"error": "File not found"}), 404
    try:
        os.remove(filepath)
        with tasks_lock:
            to_remove = [k for k, v in tasks.items() if v.get("filename") == filename]
            for k in to_remove:
                del tasks[k]
            save_tasks()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/gh/api/tasks")
@require_api_key
def list_tasks():
    with tasks_lock:
        return jsonify(list(tasks.values()))


@app.route("/gh/api/task/<task_id>")
@require_api_key
def get_task(task_id):
    with tasks_lock:
        if task_id not in tasks:
            return jsonify({"error": "Not found"}), 404
        return jsonify(tasks[task_id])





def periodic_cleanup():
    """Run cleanup every hour in background."""
    cleanup_old_tasks()
    threading.Timer(3600, periodic_cleanup).start()

if __name__ == "__main__":
    print("github_proxy.py starting...", flush=True)
    load_tasks()
    cleanup_old_tasks()
    periodic_cleanup()
    app.run(host="127.0.0.1", port=5000, debug=False)
