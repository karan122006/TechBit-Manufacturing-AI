"""A refused password is reported as that, even when the server hangs up right after refusing (as Gmail does)."""
import socketserver
import threading

from app.services.mailer import MailAccount, send_email


class _GmailLike(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 hi\r\n")
        while line := self.rfile.readline().upper():
            if line.startswith(b"EHLO"):
                self.wfile.write(b"250-hi\r\n250 AUTH LOGIN PLAIN XOAUTH2\r\n")
            elif line.startswith(b"AUTH"):
                self.wfile.write(b"535 5.7.8 Username and Password not accepted\r\n")
                return


def test_refused_password_is_not_reported_as_unreachable():
    with socketserver.TCPServer(("127.0.0.1", 0), _GmailLike) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        account = MailAccount("127.0.0.1", server.server_address[1], "a@b.my", "wrong", "a@b.my", starttls=False)
        problem = send_email("a@b.my", "s", "b", account=account)
        server.shutdown()
    assert "refused the username or password" in problem
