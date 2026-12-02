import argparse
from pathlib import Path
from threading import Thread

from practice.http import serve_practice
from teacher.http import PracticeClient, TeacherRequestHandler, serve_teacher


class ReadyTeacher(TeacherRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"status": "ready"})
        else:
            self.send_json(404, {"status": "not_found", "error": "route_not_found"})


def main():
    parser = argparse.ArgumentParser(description="Run the two classroom desks on loopback")
    parser.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--data-dir", type=Path, default=Path("."))
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    desk = "desk-a"
    with serve_practice(args.data_dir / "practice.sqlite", desk, 0) as practice:
        client = PracticeClient(desk, practice.server_port)
        with serve_teacher(args.data_dir / "teacher.sqlite", client, args.port) as teacher:
            teacher.RequestHandlerClass = ReadyTeacher
            worker = Thread(target=practice.serve_forever, daemon=True)
            worker.start()
            try:
                print(f"Teacher desk: http://{args.host}:{teacher.server_port}", flush=True)
                print(f"Practice desk: http://{args.host}:{practice.server_port}", flush=True)
                teacher.serve_forever()
            finally:
                practice.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
