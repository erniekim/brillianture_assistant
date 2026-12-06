from shared_env import *
import os
import json
import base64
import datetime
from email.mime.text import MIMEText

import i18n

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.errors import HttpError
from googleapiclient.discovery import build

# Set required permissions (Scope)
SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',
    'https://www.googleapis.com/auth/calendar'
]

class GoogleAssistantTools:
    def __init__(self):
        self.creds = self._load_and_refresh_credentials()
        # Build services
        self.gmail = build('gmail', 'v1', credentials=self.creds)
        self.calendar = build('calendar', 'v3', credentials=self.creds)

    def _load_and_refresh_credentials(self):
        token_json_str = os.getenv('GOOGLE_TOKEN_JSON')
        
        # 1. If no token info exists, authenticate anew
        if not token_json_str:
            print(i18n.localize("토큰 정보가 없습니다. 새로 인증을 시작합니다...", "No token information found. Starting new authentication..."))
            return self._authenticate_new_user()

        try:
            token_info = json.loads(token_json_str)
            creds = Credentials.from_authorized_user_info(token_info, scopes=SCOPES)
        except Exception as e:
            print(i18n.localize(f"토큰 파싱 실패: {e}. 재인증을 시도합니다.", f"Token parsing failed: {e}. Retrying authentication."))
            return self._authenticate_new_user()

        # 2. Check token expiry and attempt refresh
        if creds and creds.expired and creds.refresh_token:
            print(i18n.localize("Access Token이 만료되었습니다. 갱신을 시도합니다...", "Access Token expired. Attempting to refresh..."))
            try:
                creds.refresh(Request())
                self._save_updated_token(creds)
            except Exception as e:
                # Re-authenticate on refresh failure (e.g. invalid_grant)
                if "invalid_grant" in str(e):
                    print(i18n.localize("⚠️ Refresh Token이 만료되었거나 취소되었습니다. 다시 인증이 필요합니다.", "⚠️ Refresh Token has expired or been revoked. Re-authentication is required."))
                    return self._authenticate_new_user()
                else:
                    print(i18n.localize(f"토큰 갱신 중 일반 오류 발생: {e}", f"General error while refreshing token: {e}"))
                    raise e
        
        return creds

    def _authenticate_new_user(self):
        """Open the browser to log in anew and save the token."""
        flow = InstalledAppFlow.from_client_secrets_file(
            'client_secret.json', 
            scopes=SCOPES
        )
        creds = flow.run_local_server(port=0)
        self._save_updated_token(creds)
        return creds
    
    def _save_updated_token(self, creds):
        """
        Save refreshed or newly issued token info to the .env file.
        Overwrite via direct file stream instead of dotenv set_key to avoid Docker bind mount error (Errno 16).
        """
        updated_token_info = {
            "token": creds.token,
            "refresh_token": creds.refresh_token,
            "token_uri": creds.token_uri,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "scopes": creds.scopes,
            "expiry": creds.expiry.isoformat() + 'Z' if creds.expiry else None
        }
        
        updated_token_json = json.dumps(updated_token_info)
        env_path = '.env'
        
        # 1. Read the existing .env file
        lines = []
        if os.path.exists(env_path):
            with open(env_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                
        # 2. Update GOOGLE_TOKEN_JSON contents
        key_found = False
        new_lines = []
        for line in lines:
            if line.startswith('GOOGLE_TOKEN_JSON='):
                new_lines.append(f'GOOGLE_TOKEN_JSON={updated_token_json}\n')
                key_found = True
            else:
                new_lines.append(line)
                
        if not key_found:
            new_lines.append(f'GOOGLE_TOKEN_JSON={updated_token_json}\n')
            
        # 3. Modify file directly (bypassing os.replace)
        with open(env_path, 'w', encoding='utf-8') as f:
            f.writelines(new_lines)
        
        # 4. Reflect in-memory environment variables immediately
        os.environ["GOOGLE_TOKEN_JSON"] = updated_token_json
        
        print(i18n.localize("✅ 새로운 토큰이 .env 파일과 환경 변수에 성공적으로 저장되었습니다.", "✅ New token successfully saved to the .env file and environment variables."))

    # --- Gmail Tools ---
    def search_messages(self, query, max_results=5):
        """Search mail and return a list."""
        results = self.gmail.users().messages().list(userId='me', q=query, maxResults=max_results).execute()
        messages = results.get('messages', [])
        
        summary_list = []
        for msg in messages:
            detail = self.gmail.users().messages().get(userId='me', id=msg['id']).execute()
            snippet = detail.get('snippet')
            summary_list.append({"id": msg['id'], "snippet": snippet})
        return summary_list

    def send_email(self, to, subject, body):
        """Send an email."""
        message = MIMEText(body)
        message['to'] = to
        message['subject'] = subject
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode()
        
        try:
            sent_msg = self.gmail.users().messages().send(userId='me', body={'raw': raw_message}).execute()
            return f"Successfully sent email. Message ID: {sent_msg['id']}"
        except Exception as e:
            return f"An error occurred: {e}"

    # --- Calendar Tools ---
    def get_upcoming_events(self, max_results=10):
        """Retrieve events after the current time."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        events_result = self.calendar.events().list(
            calendarId='primary', timeMin=now,
            maxResults=max_results, singleEvents=True,
            orderBy='startTime').execute()
        events = events_result.get('items', [])

        if not events:
            return "No upcoming events found."
        
        event_list = []
        for event in events:
            start = event['start'].get('dateTime', event['start'].get('date'))
            event_list.append({
                "start": start,
                "summary": event.get('summary'),
                "id": event.get('id')
            })
        return event_list

    def create_event(self, summary, start_iso, end_iso, description=""):
        """Register a new event in the calendar."""
        event_body = {
            'summary': summary,
            'description': description,
            'start': {'dateTime': start_iso, 'timeZone': 'Asia/Seoul'},
            'end': {'dateTime': end_iso, 'timeZone': 'Asia/Seoul'},
        }
        
        try:
            event = self.calendar.events().insert(
                calendarId='primary', 
                body=event_body
            ).execute()
            
            link = event.get('htmlLink')
            print(i18n.localize(f"✅ 일정 생성 성공: {summary} ({link})", f"✅ Event created successfully: {summary} ({link})"))
            return f"Event created: {link}"

        except HttpError as error:
            if error.resp.status == 403:
                print(i18n.localize("❌ Google Calendar API가 활성화되지 않았거나 권한이 없습니다. 콘솔에서 API를 활성화하세요.", "❌ Google Calendar API is not enabled or permission is denied. Please enable the API in the console."))
                return "Error: API not enabled or Access Denied."
            else:
                print(i18n.localize(f"❌ 구글 캘린더 API 오류 발생: {error}", f"❌ Google Calendar API error occurred: {error}"))
                return f"Error: {error}"
        except Exception as e:
            print(i18n.localize(f"❌ 일정 생성 중 예기치 못한 오류: {e}", f"❌ Unexpected error while creating the event: {e}"))
            return f"Unexpected Error: {e}"