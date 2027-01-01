from flask import Flask

app = Flask(__name__)


@app.route("/")
def index():
    return helper()


def helper():
    return "ok"


@app.teardown_request
def teardown(error):
    return None
