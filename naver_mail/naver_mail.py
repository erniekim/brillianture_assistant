import imaplib
import email
from email.header import decode_header
from datetime import datetime, timedelta
import re
import os
import i18n


class NaverEmail:
    """Naver email IMAP retrieval class"""

    def __init__(self):
        self.user = os.getenv("NAVER_USER")
        self.password = os.getenv("NAVER_PW")

    def _decode_mime_header(self, header_value: str) -> str:
        """Decode encoded email headers into a string"""
        if not header_value:
            return ""
        decoded_list = decode_header(header_value)
        result = ""
        for decoded_string, charset in decoded_list:
            if isinstance(decoded_string, bytes):
                charset = charset or "utf-8"
                try:
                    result += decoded_string.decode(charset, errors="replace")
                except Exception:
                    result += decoded_string.decode("utf-8", errors="replace")
            else:
                result += str(decoded_string)
        return result

    def _extract_body(self, msg: email.message.Message) -> str:
        """Extract body text from an email message object"""
        body = ""
        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                content_disposition = str(part.get("Content-Disposition"))
                if content_type == "text/plain" and "attachment" not in content_disposition:
                    body_bytes = part.get_payload(decode=True)
                    body = body_bytes.decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                    break
        else:
            body_bytes = msg.get_payload(decode=True)
            body = body_bytes.decode(
                msg.get_content_charset() or "utf-8", errors="replace"
            )
        return body

    def inquire_naver_emails(
        self,
        is_unread_only: bool = True,
        start_date: str = None,
        end_date: str = None,
        search_keyword: str = None,
        max_count: int = 10,
    ) -> str:
        """
        Retrieve Naver emails under various conditions (read status, period, search keyword, etc.).
        """
        try:
            mail = imaplib.IMAP4_SSL("imap.naver.com", 993)
            mail.login(self.user, self.password)
            mail.select("INBOX", readonly=True)

            search_terms = []

            # 1. Read/unread condition
            if is_unread_only:
                search_terms.append("UNSEEN")

            # 2. Start date condition (convert YYYYMMDD to DD-Mon-YYYY)
            if start_date:
                s_dt = datetime.strptime(start_date, "%Y%m%d")
                search_terms.append(f'SINCE "{s_dt.strftime("%d-%b-%Y")}"')

            # 3. End date condition (use timedelta to avoid month-end/year-end date errors)
            if end_date:
                e_dt = datetime.strptime(end_date, "%Y%m%d")
                e_dt_next = e_dt + timedelta(days=1)
                search_terms.append(f'BEFORE "{e_dt_next.strftime("%d-%b-%Y")}"')

            # 4. Subject keyword condition
            if search_keyword:
                search_terms.append(f'SUBJECT "{search_keyword}"')

            # Build the IMAP search query (space-separated without parentheses)
            search_criterion = " ".join(search_terms) if search_terms else "ALL"

            status, messages = mail.search(None, search_criterion)

            if status != "OK" or not messages[0]:
                mail.logout()
                return i18n.localize("조건에 해당하는 메일이 없습니다.", "No emails match the criteria.")

            mail_ids = messages[0].split()
            total_found = len(mail_ids)

            # Sort by latest and slice the top max_count entries
            latest_ids = mail_ids[-max_count:]

            email_list = []
            for mail_id in reversed(latest_ids):
                _, msg_data = mail.fetch(mail_id, "(RFC822)")
                for response_part in msg_data:
                    if isinstance(response_part, tuple):
                        msg = email.message_from_bytes(response_part[1])

                        subject = self._decode_mime_header(msg.get("Subject"))
                        sender = self._decode_mime_header(msg.get("From"))
                        date = msg.get("Date")

                        body = self._extract_body(msg)
                        clean_body = re.sub(r"\s+", " ", body).strip()

                        summary = i18n.localize(
                            f"보낸사람: {sender}\n날짜: {date}\n제목: {subject}\n본문: {clean_body[:200]}...\n",
                            f"From: {sender}\nDate: {date}\nSubject: {subject}\nBody: {clean_body[:200]}...\n",
                        )
                        email_list.append(summary)

            mail.logout()

            header_text = i18n.localize(
                f"[조회 결과: 조건 일치 메일 총 {total_found}건 중 최신 {len(email_list)}건 표시]\n",
                f"[Results: showing latest {len(email_list)} of {total_found} matching emails]\n",
            )
            return header_text + "\n-------------------\n".join(email_list)

        except Exception as e:
            return i18n.localize(f"메일 조회 실패: {str(e)}", f"Failed to fetch emails: {str(e)}")