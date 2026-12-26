"""Sticker maker. Setup: pip install flask instaloader pillow requests
Run: python app.py   then open http://127.0.0.1:5000
Background removal runs in the visitor's browser. """
import base64, io, re
from urllib.parse import unquote
import requests, instaloader
from flask import Flask, request, render_template_string
from PIL import Image, ImageFilter, ImageOps

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024

def resolve(link):
    """Turn an instagram.com/share/... link into the real post link."""
    m = re.search(r"instagram\.com/share/[\w/-]+", link)
    if not m:
        return link
    try:
        r = requests.get("https://www." + m.group(0), timeout=20,
                         headers={"User-Agent": "Mozilla/5.0"})
    except requests.RequestException:
        r = None
    final = unquote(r.url) if r is not None else ""
    if not re.search(r"/(p|reel|tv)/", final):
        raise ValueError("Couldn't open that share link. Open it in your browser, then paste "
                         "the address that has /p/ or /reel/ in it.")
    return final

def fetch(link):
    link = resolve(link)
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(?:p|reel|tv)/([\w-]+)", link)
    if not m:
        raise ValueError("That isn't an Instagram post or reel link.")
    try:
        loader = instaloader.Instaloader(quiet=True, max_connection_attempts=1)
        post = instaloader.Post.from_shortcode(loader.context, m.group(1))
        r = requests.get(post.url, timeout=20)
        r.raise_for_status()
        return r.content
    except Exception:
        raise ValueError("Instagram didn't give up that post (private, or it is blocking requests). "
                         "Screenshot it and upload the image below instead.")

def make_sticker(data, border):
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGBA")
    img.thumbnail((1024, 1024))
    if img.getbbox():
        img = img.crop(img.getbbox())   # trim transparent edges
    pad = 14 if border else 0
    img = ImageOps.contain(img, (512 - 2 * pad, 512 - 2 * pad))
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    canvas.paste(img, ((512 - img.width) // 2, (512 - img.height) // 2), img)
    if border:
        edge = canvas.getchannel("A").filter(ImageFilter.MaxFilter(21))
        white = Image.new("RGBA", canvas.size, "white")
        white.putalpha(edge)
        canvas = Image.alpha_composite(white, canvas)
    for quality in (90, 80, 65, 50, 35, 20):   # WhatsApp limit: 100 KB
        out = io.BytesIO()
        canvas.save(out, "WEBP", quality=quality)
        if out.tell() <= 100_000:
            break
    return base64.b64encode(out.getvalue()).decode()

PAGE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Peel: post to sticker</title>
<style>
body{margin:0;background:#2743c9;color:#fff;font:17px/1.5 system-ui,sans-serif}
main{max-width:30rem;margin:auto;padding:2rem 1.25rem}
h1{font:900 2.4rem/1.1 "Arial Rounded MT Bold",system-ui,sans-serif;margin:0 0 1.5rem}
input[type=url]{box-sizing:border-box;width:100%;padding:.8rem;border:0;border-radius:8px;font:inherit}
label{display:block;margin:.8rem 0}
button,a.get{display:inline-block;background:#ffd43b;color:#16205c;border:0;border-radius:99px;
 padding:.8rem 1.6rem;font:700 1rem system-ui;text-decoration:none;cursor:pointer}
img{display:block;width:min(100%,320px);margin:2rem auto 1rem;transform:rotate(-3deg);
 filter:drop-shadow(0 12px 14px #0006)}
.err{background:#fff;color:#8a1020;padding:.8rem;border-radius:8px}
</style>
<main><h1>Peel a sticker off a post</h1>
<form method="post" enctype="multipart/form-data">
<label>Instagram link<input type="url" name="link" placeholder="https://www.instagram.com/p/..."></label>
<label>Or upload a screenshot<br><input type="file" name="file" accept="image/*"></label>
<label><input type="checkbox" id="cut"> Remove the background</label>
<label><input type="checkbox" name="border" checked> White outline</label>
<button>Make sticker</button> <p id="status" role="status"></p></form>
<script type="module">
const form = document.querySelector("form"), cut = document.querySelector("#cut");
const note = document.querySelector("#status"), button = form.querySelector("button");
form.addEventListener("submit", async (e) => {
  if (!cut.checked) return;
  e.preventDefault();
  const input = form.elements.file;
  button.disabled = true;
  try {
    let image = input.files[0];
    if (!image) {
      note.textContent = "Getting the post from Instagram.";
      const body = new FormData();
      body.append("link", form.elements.link.value);
      const res = await fetch("/fetch", { method: "POST", body });
      if (!res.ok) throw new Error(await res.text());
      const got = await res.blob();
      image = new Blob([got], { type: "image/jpeg" });
    }
    note.textContent = "Removing background. The first time can take a minute or more.";
    const { removeBackground } = await import("https://cdn.jsdelivr.net/npm/@imgly/background-removal@1.5.5/+esm");
    const blob = await removeBackground(image, { model: "isnet_quint8" });
    const data = new DataTransfer();
    data.items.add(new File([blob], "cutout.png", { type: "image/png" }));
    input.files = data.files;
    form.submit();
  } catch (err) {
    note.textContent = "That didn't work. " + err.message;
    button.disabled = false;
  }
});
</script>
{% if error %}<p class="err">{{error}}</p>{% endif %}
{% if sticker %}<img alt="Your sticker" src="data:image/webp;base64,{{sticker}}">
<a class="get" download="sticker.webp" href="data:image/webp;base64,{{sticker}}">Download sticker</a>{% endif %}
</main>"""

@app.post("/fetch")
def fetch_image():
    try:
        return fetch(request.form.get("link", "")), {"Content-Type": "application/octet-stream"}
    except ValueError as e:
        return str(e), 400

@app.route("/", methods=["GET", "POST"])
def home():
    sticker = error = None
    if request.method == "POST":
        try:
            f = request.files.get("file")
            data = f.read() if f and f.filename else fetch(request.form.get("link", ""))
            sticker = make_sticker(data, "border" in request.form)
        except ValueError as e:
            error = str(e)
        except OSError:
            error = "That file couldn't be read as an image."
    return render_template_string(PAGE, sticker=sticker, error=error)

if __name__ == "__main__":
    app.run(port=5000)