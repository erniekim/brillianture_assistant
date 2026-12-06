from db import get_connection
from datetime import datetime
import os
from typing import List
import i18n

class SQLWikiManager:
    def __init__(self):
        # Initial connection setup
        self.conn = get_connection()

    def _ensure_connection(self):
        """Check DB connection status and reconnect if disconnected."""
        try:
            if self.conn is None or not self.conn.is_connected():
                print(i18n.localize("🔄 MySQL 연결 재시도 중...", "🔄 Retrying MySQL connection..."))
                self.conn = get_connection()
        except Exception as e:
            print(i18n.localize(f"⚠️ DB 연결 재시도 실패: {e}", f"⚠️ DB connection retry failed: {e}"))

    async def sync_all_md_files(self, storage_path: str):
        """Reflect only changed files into DB based on file modification time."""
        self._ensure_connection()
        cursor = None
        try:
            cursor = self.conn.cursor()
            count = 0
            for root, dirs, files in os.walk(storage_path):
                for filename in files:
                    if filename.endswith('.md'):
                        file_path = os.path.join(root, filename)
                        mtime = datetime.fromtimestamp(os.path.getmtime(file_path))
                        
                        with open(file_path, 'r', encoding='utf-8') as f:
                            content = f.read()
                        
                        title = filename.replace('.md', '')
                        rel_path = os.path.relpath(file_path, storage_path)

                        # MySQL-specific ON DUPLICATE KEY UPDATE syntax
                        sql = """
                        INSERT INTO wiki_pages (title, content, relative_path, user_id, updated_at)
                        VALUES (%s, %s, %s, 'common', %s)
                        ON DUPLICATE KEY UPDATE 
                            content = VALUES(content),
                            relative_path = VALUES(relative_path),
                            updated_at = VALUES(updated_at)
                        """
                        cursor.execute(sql, (title, content, rel_path, mtime))
                        count += 1
            
            self.conn.commit()
            print(i18n.localize(f"✨ Wiki DB 동기화 완료: 총 {count}개 파일 처리됨", f"✨ Wiki DB synchronization complete: {count} files processed in total"))
        except Exception as e:
            print(i18n.localize(f"⚠️ Wiki 동기화 오류: {e}", f"⚠️ Wiki synchronization error: {e}"))
        finally:
            if cursor: cursor.close()
            # Do not close self.conn here (done at application shutdown)

    async def search_keyword(self, query: str, top_k: int = 2):
        """Hybrid keyword search using MySQL FULLTEXT index"""
        self._ensure_connection()
        cursor = None
        try:
            cursor = self.conn.cursor()
            # MATCH AGAINST is suitable for MySQL FTS.
            # If no FULLTEXT index exists, can fall back to LIKE %s%.
            sql = """
            SELECT title FROM wiki_pages 
            WHERE MATCH(title, content) AGAINST(%s IN NATURAL LANGUAGE MODE)
            AND user_id = 'common'
            LIMIT %s
            """
            cursor.execute(sql, (query, top_k))
            return [row[0] for row in cursor.fetchall()]
        except Exception as e:
            # Fallback for missing FULLTEXT index (LIKE search)
            try:
                search_query = f"%{query}%"
                sql = "SELECT title FROM wiki_pages WHERE (content LIKE %s OR title LIKE %s) AND user_id = 'common' LIMIT %s"
                cursor.execute(sql, (search_query, search_query, top_k))
                return [row[0] for row in cursor.fetchall()]
            except:
                print(f"⚠️ DB Search Error: {e}")
                return []
        finally:
            if cursor: cursor.close()

    async def get_content_from_db(self, title: str) -> str:
        """Fetch the body corresponding to the title from SQL DB."""
        self._ensure_connection()
        cursor = None
        try:
            cursor = self.conn.cursor()
            query = "SELECT content FROM wiki_pages WHERE title = %s"
            cursor.execute(query, (title,))
            result = cursor.fetchone()
            return result[0] if result else ""
        except Exception as e:
            print(f"⚠️ DB Content Retrieval Error: {e}")
            return ""
        finally:
            if cursor: cursor.close()

    def get_content_from_db_sync(self, title: str) -> str:
        """Fetch the body corresponding to the title from SQL DB."""
        self._ensure_connection()
        cursor = None
        try:
            cursor = self.conn.cursor()
            query = "SELECT content FROM wiki_pages WHERE title = %s"
            cursor.execute(query, (title,))
            result = cursor.fetchone()
            return result[0] if result else ""
        except Exception as e:
            print(f"⚠️ DB Content Retrieval Error: {e}")
            return ""
        finally:
            if cursor: cursor.close()
    
    async def get_all_pages(self) -> List[dict]:
        """Fetch all wiki pages for migration and bulk processing."""
        self._ensure_connection()
        cursor = None
        try:
            # By default, return as dict form (may vary by settings)
            # Here, create dict based on index.
            cursor = self.conn.cursor()
            sql = "SELECT title, content FROM wiki_pages WHERE user_id = 'common'"
            cursor.execute(sql)
            
            rows = cursor.fetchall()
            # Convert to list of dicts for convenient use in migration code
            return [{"title": row[0], "content": row[1]} for row in rows]
            
        except Exception as e:
            print(i18n.localize(f"⚠️ DB 전체 페이지 로드 오류: {e}", f"⚠️ Error loading all pages from DB: {e}"))
            return []
        finally:
            if cursor: cursor.close()

    async def retrieve_relevant_wiki_summaries(self, query: str, top_k: int = 5) -> str:
        """
        Extract titles and leading excerpts (abstracts) of wiki docs related to the user query.
        Returns the result as a string in a list format readable by the agent.
        """
        self._ensure_connection()
        cursor = None
        try:
            cursor = self.conn.cursor()
            # 1. Search related docs (fetch title and first 300 chars of body)
            # Use SUBSTRING to reduce data transfer.
            sql = """
            SELECT title, SUBSTRING(content, 1, 300) as summary
            FROM wiki_pages 
            WHERE MATCH(title, content) AGAINST(%s IN NATURAL LANGUAGE MODE)
            AND user_id = 'common'
            LIMIT %s
            """
            cursor.execute(sql, (query, top_k))
            rows = cursor.fetchall()

            if not rows:
                # Fallback to LIKE if no search results
                search_query = f"%{query}%"
                sql = """
                SELECT title, SUBSTRING(content, 1, 300) 
                FROM wiki_pages 
                WHERE (title LIKE %s OR content LIKE %s) AND user_id = 'common' 
                LIMIT %s
                """
                cursor.execute(sql, (search_query, search_query, top_k))
                rows = cursor.fetchall()

            # 2. Text formatting for the agent
            if not rows:
                return i18n.localize("관련된 위키 문서를 찾지 못했습니다.", "No related wiki documents found.")

            summary_text = i18n.localize("### [관련 위키 문서 요약 목록]\n", "### [Related Wiki Document Summaries]\n")
            for title, summary in rows:
                # Remove newline chars for readability
                clean_summary = summary.replace('\n', ' ').strip()
                summary_text += f"- **{title}**: {clean_summary}...\n"
            
            return summary_text

        except Exception as e:
            print(f"⚠️ Summary Retrieval Error: {e}")
            return i18n.localize("위키 요약을 불러오는 중 오류가 발생했습니다.", "An error occurred while loading wiki summaries.")
        finally:
            if cursor: cursor.close()

    def close_all(self):
        """Explicitly called at application shutdown."""
        if self.conn and self.conn.is_connected():
            self.conn.close()
            print("🔌 DB Connection closed safely.")