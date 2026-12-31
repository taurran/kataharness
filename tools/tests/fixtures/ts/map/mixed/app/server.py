from app.render import render


def serve(name):
    return render(name) + send(name)
