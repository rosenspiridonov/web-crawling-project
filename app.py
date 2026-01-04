from datetime import datetime, timezone
import os

from flask import Flask, render_template, request

from crawler import crawl_site

app = Flask(__name__)


def default_ui_output_path():
    base_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(base_dir, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return os.path.join(base_dir, f"crawl_{timestamp}.json")


@app.route("/", methods=["GET", "POST"])
def index():
    data = None
    error = None

    if request.method == "POST":
        url = request.form.get("url", "").strip()
        keyword = request.form.get("keyword", "").strip()
        insecure = request.form.get("insecure") == "on"
        try:
            max_pages = int(request.form.get("max_pages", 1))
        except ValueError:
            max_pages = 1

        if not url:
            error = "URL is required."
        else:
            output_path = default_ui_output_path()
            data = crawl_site(
                url,
                max_pages=max_pages,
                keyword=keyword or None,
                output_path=output_path,
                insecure=insecure,
            )

    return render_template("index.html", data=data, error=error)


if __name__ == "__main__":
    app.run(debug=True, port=5050)
