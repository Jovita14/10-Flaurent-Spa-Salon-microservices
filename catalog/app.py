from flask import Flask

from obs import setup_observability

app = Flask(__name__)
log = setup_observability(app, "catalog")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)