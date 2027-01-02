"""Disposable app server; email is captured in a private temporary outbox."""
import os
from pathlib import Path
import sys
import tempfile
from fastapi import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    with tempfile.TemporaryDirectory(prefix="ral-e2e-") as folder:
        os.environ.update(DATABASE_URL="", DATA_DIR=folder + "/data", EXPERIMENTS_DIR=folder + "/experiments", HOSTED="0", UI_TOKEN="", ALLOW_SIGNUP="1", USE_API="0", ALLOW_CODE_EXECUTION="0", RUNNER_ALLOW_PIP="0", SMTP_HOST="smtp.test", SMTP_FROM="qa@example.test", RESEND_API_KEY="", PUBLIC_APP_URL="http://127.0.0.1:8765")
        from memory import accounts, account_email
        user = accounts.create_user("owner@example.test", "Fixture!Password123")
        accounts.verify_email_token(accounts.issue_account_token(user.user_id, "verify_email"))
        outbox = []
        account_email.send_verification = lambda email, token: outbox.append({"email": email, "token": token})
        account_email.send_password_reset = lambda email, token: outbox.append({"email": email, "token": token})
        from ui.app import app, _require_user, _set_account_cookie
        from fastapi.responses import JSONResponse
        from fastapi import HTTPException

        @app.post("/__qa/google-session")
        def google_session(request: Request):
            from memory import oauth
            google = oauth.sign_in("google", "qa-subject", "google@example.test", True)
            response = JSONResponse({"email": google.email})
            _set_account_cookie(response, google, request)
            return response

        @app.get("/__qa/outbox")
        def messages(request: Request):
            if _require_user(request).role != "owner":
                raise HTTPException(status_code=403)
            return JSONResponse(outbox)

        import uvicorn
        uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")


if __name__ == "__main__":
    main()
