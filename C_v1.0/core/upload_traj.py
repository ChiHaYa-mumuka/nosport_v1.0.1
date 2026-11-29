"""上传轨迹 txt 到 /f/api/uploadFile（等价小程序 writeFile 的上传）。

用法: python upload_traj.py <detailId> <txt文件> [--dry]

⚠ 这个文件含上游签名盐，**不要提交到公开仓库**（已在 .gitignore 里）。
   盐从环境变量读，读不到就用下面的兜底值，保证发布包开箱能用。
"""
import hashlib
import os
import sys
import time
import urllib.request
import uuid

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

API = os.environ.get("SPORTOA_API", "https://run.sportoa.com")
OPENID = os.environ.get("SPORTOA_OPENID", "")   # 运行时从 fake_run.OPENID 取，不写死
DATAKEY = os.environ.get("SALT_COMMON", "")   # 真值放 .env，仓库里不放
UA = ("Mozilla/5.0 (Linux; Android 14; V2353A) AppleWebKit/537.36 "
      "MicroMessenger/8.0.80 MiniProgramEnv/android")
REF = "https://servicewechat.com/wx176f46c77bc19ed6/124/page-frame.html"


def sort_key(d, salt):
    out = []
    for k in sorted(d):
        v = d[k]
        if v in ("", 0, "0", False, None):
            continue
        out.append("%s=%s" % (k, v))
    return ("&".join(out) + "&key=") + salt


def md5(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _openid():
    """拿当前登录的 openid：环境变量 > 模块级 OPENID > fake_run.OPENID。"""
    oid = os.environ.get("SPORTOA_OPENID") or OPENID
    if oid:
        return oid
    try:
        import fake_run as _fr
        return _fr.OPENID or ""
    except Exception:
        return ""


def upload(detail_id, txt_path, dry=False):
    openid = _openid()
    if not openid:
        raise RuntimeError("拿不到 openid：请先登录（或设置 SPORTOA_OPENID）")
    batch = int(time.time() * 1000)
    sign = md5(sort_key(
        {"openid": openid, "fileType": 2, "imageType": 1, "batchNo": batch},
        DATAKEY))
    fields = {
        "openid": openid, "fileType": "2", "imageType": "1",
        "schoolId": "", "batchNo": str(batch), "sign": sign,
        "detailId": detail_id, "uploadImagetype": "",
    }
    bnd = "----WebKitFormBoundary" + uuid.uuid4().hex[:16]
    body = b""
    for k, v in fields.items():
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                 % (bnd, k, v)).encode()
    data = open(txt_path, "rb").read()
    body += ('--%s\r\nContent-Disposition: form-data; name="fileImg"; '
             'filename="%s.txt"\r\nContent-Type: text/plain\r\n\r\n'
             % (bnd, detail_id)).encode()
    body += (data + ("\r\n--%s--\r\n" % bnd).encode())
    print("sign:", sign, "batch:", batch, "bytes:", len(body))
    if dry:
        print("[dry] skip")
        return None
    req = urllib.request.Request(
        API + "/f/api/uploadFile", data=body, method="POST",
        headers={
            "Content-Type": "multipart/form-data; boundary=" + bnd,
            "User-Agent": UA, "Referer": REF,
        })
    with urllib.request.urlopen(req, timeout=60) as r:
        txt = r.read().decode("utf-8", errors="replace")
    print("resp:", txt[:500])
    return txt


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        raise SystemExit(2)
    upload(sys.argv[1], sys.argv[2], dry="--dry" in sys.argv)
