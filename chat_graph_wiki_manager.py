import asyncio
from typing import List, Optional, Literal
from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable, SessionExpired, DriverError, TransientError
from datetime import datetime
import os

import i18n


class WikiGraph:
    def __init__(self, uri=None, user="", password=""):
        self.uri = uri or os.environ.get("MEMGRAPH_URI") or "bolt://127.0.0.1:7687"
        self.auth = (user, password)
        self.driver = GraphDatabase.driver(
            uri=self.uri,
            auth=self.auth,
            liveness_check_timeout=600,
            max_connection_lifetime=3600,
            keep_alive=True
        )

    def close(self):
        self.driver.close()

    def _reconnect(self):
        try:
            self.driver.close()
        except:
            pass
        self.driver = GraphDatabase.driver(self.uri, auth=self.auth)

    async def _execute_with_retry(self, func, *args, max_retries=5):
        for attempt in range(max_retries):
            try:
                with self.driver.session() as session:
                    if asyncio.iscoroutinefunction(func):
                        return await func(session, *args)
                    else:
                        return func(session, *args)

            except (ServiceUnavailable, SessionExpired, DriverError, TransientError) as e:
                wait_time = (2 ** attempt)
                print(i18n.localize(f"🔗 [Neo4j Retry] 연결 오류 ({e}). {wait_time}초 후 재시도...", f"🔗 [Neo4j Retry] Connection error ({e}). Retrying in {wait_time}s..."))
                if attempt == max_retries - 1:
                    raise e
                self._reconnect()
                await asyncio.sleep(wait_time)
            except Exception as e:
                print(i18n.localize(f"❌ [Neo4j Fatal] 에러: {e}", f"❌ [Neo4j Fatal] Error: {e}"))
                raise e

    # =========================================================================
    # 1. Add knowledge (stored as shared/personal depending on whether user_id is present)
    # =========================================================================
    async def add_knowledge(self, relations: List[list], user_id: Optional[str] = None, page_id: Optional[str] = None):
        """
        - If user_id is provided: store as that user's personal knowledge
        - If user_id is None: store as shared (global) knowledge
        """
        def _upsert_batch(session, rels, uid, pid):
            if uid:
                # [Personal knowledge storage] assign the user_id attribute
                query = """
                UNWIND $data AS item
                MERGE (s:Entity {name: item.sub, user_id: $uid})
                MERGE (o:Entity {name: item.obj, user_id: $uid})
                WITH s, o, item
                MERGE (s)-[r:RELATED {type: item.rel, user_id: $uid}]->(o)
                SET r.page_id = $pid, r.updated_at = timestamp()
                """
            else:
                # [Shared knowledge storage] handle the MERGE syntax
                query = """
                UNWIND $data AS item
                MERGE (s:Entity {name: item.sub})
                  ON CREATE SET s.is_global = true
                MERGE (o:Entity {name: item.obj})
                  ON CREATE SET o.is_global = true
                WITH s, o, item
                WHERE s.user_id IS NULL AND o.user_id IS NULL
                MERGE (s)-[r:RELATED {type: item.rel}]->(o)
                SET r.page_id = $pid, r.updated_at = timestamp()
                """

            batch_data = [
                {"sub": str(item[0]), "rel": str(item[1]), "obj": str(item[2])}
                for item in rels if isinstance(item, list) and len(item) >= 3
            ]

            if batch_data:
                session.execute_write(lambda tx: tx.run(query, data=batch_data, uid=uid, pid=pid))

        await self._execute_with_retry(_upsert_batch, relations, user_id, page_id)

    # =========================================================================
    # 2. 1-Hop context lookup (shared/personal/combined selection)
    # =========================================================================
    async def get_related_context(
        self, 
        keywords: List[str], 
        user_id: Optional[str] = None, 
        scope: Literal["all", "personal", "global"] = "all"
    ) -> str:
        """
        - scope="all": shared knowledge + my personal knowledge (excluding others' knowledge)
        - scope="personal": only my personal knowledge
        - scope="global": only shared knowledge (nodes without user_id)
        """
        if not keywords:
            return ""

        def _fetch(session, kws, uid, scp):
            if scp == "personal" and uid:
                match_clause = "MATCH (n:Entity {user_id: $uid})-[r:RELATED {user_id: $uid}]->(m:Entity {user_id: $uid})"
            elif scp == "global":
                match_clause = "MATCH (n:Entity)-[r:RELATED]->(m:Entity) WHERE n.user_id IS NULL AND m.user_id IS NULL AND r.user_id IS NULL"
            else:  # "all" - shared data or my personal data only
                match_clause = """
                MATCH (n:Entity)-[r:RELATED]->(m:Entity)
                WHERE (n.user_id IS NULL OR n.user_id = $uid)
                  AND (m.user_id IS NULL OR m.user_id = $uid)
                  AND (r.user_id IS NULL OR r.user_id = $uid)
                """

            query = f"""
            {match_clause}
            AND (n.name IN $keywords OR m.name IN $keywords)
            RETURN n.name + ' --(' + coalesce(r.type, '') + ')--> ' + m.name as relation
            LIMIT 20
            """
            result = session.run(query, keywords=kws, uid=uid)
            return [record['relation'] for record in result]

        context = await self._execute_with_retry(_fetch, keywords, user_id, scope)
        return "\n**Graph Knowledge**:\n- " + "\n- ".join(context) if context else ""

    # =========================================================================
    # 3. 2-Hop context lookup (shared/personal/combined selection)
    # =========================================================================
    async def get_related_context_2hop(
        self, 
        seed_keywords: List[str], 
        user_id: Optional[str] = None, 
        scope: Literal["all", "personal", "global"] = "all"
    ) -> str:
        if not seed_keywords:
            return ""

        def _fetch_2hop(session, seeds, uid, scp):
            if scp == "personal" and uid:
                where_cond = "seed.user_id = $uid AND other.user_id = $uid AND subj.user_id = $uid AND obj.user_id = $uid AND rel.user_id = $uid"
            elif scp == "global":
                where_cond = "seed.user_id IS NULL AND other.user_id IS NULL AND subj.user_id IS NULL AND obj.user_id IS NULL AND rel.user_id IS NULL"
            else: # "all"
                where_cond = """
                (seed.user_id IS NULL OR seed.user_id = $uid) AND
                (other.user_id IS NULL OR other.user_id = $uid) AND
                (subj.user_id IS NULL OR subj.user_id = $uid) AND
                (obj.user_id IS NULL OR obj.user_id = $uid) AND
                (rel.user_id IS NULL OR rel.user_id = $uid)
                """

            query = f"""
            MATCH (seed:Entity)
            WHERE seed.name IN $seeds
            OPTIONAL MATCH path = (seed)-[:RELATED*1..2]-(other:Entity)
            WITH DISTINCT other AS neighborNode, seed
            WITH collect(neighborNode) + collect(seed) AS neighborNodes
            MATCH (subj:Entity)-[rel:RELATED]-(obj:Entity)
            WHERE (subj IN neighborNodes OR obj IN neighborNodes)
            AND subj <> obj
            AND {where_cond}
            RETURN DISTINCT subj.name + ' --[' + type(rel) + '(' + coalesce(rel.type, '') + ')]--> ' + obj.name AS spo_line
            LIMIT 100
            """

            result = session.run(query, seeds=seeds, uid=uid)
            return [record['spo_line'] for record in result]

        try:
            spo_lines = await self._execute_with_retry(_fetch_2hop, seed_keywords, user_id, scope)
        except Exception as e:
            print(f"⚠️ KG 2-hop extraction failed: {e}")
            return ""

        if not spo_lines:
            return await self.get_related_context(seed_keywords, user_id=user_id, scope=scope)

        lines = [f"[Knowledge Graph Subgraph - Scope: {scope} (User: {user_id or 'None'})]"]
        for line in spo_lines:
            lines.append(f"   {line}")
        lines.append("[End Subgraph]")

        return "\n".join(lines)
    
    # =========================================================================
    # 4. Save user daily log (add target_date attribute)
    # =========================================================================
    async def add_user_log(
        self, 
        user_id: str, 
        log_content: str, 
        date: Optional[str] = None, 
        target_date: Optional[str] = None
    ) -> str:
        from datetime import datetime, timezone

        now_utc = datetime.now(timezone.utc)
        record_date = date or now_utc.strftime("%Y-%m-%d")
        final_target_date = target_date or record_date

        log_id = f"log_{user_id}_{record_date}_{now_utc.strftime('%H%M%S')}"

        def _store_log(session, uid, content, log_id, r_date, t_date):
            query = (
                "MERGE (l:Log {id: $log_id}) "
                "SET l.content = $content, "
                "    l.date = $r_date, "
                "    l.target_date = $t_date, "
                "    l.created_at = timestamp(), "
                "    l.user_id = $uid "
                "MERGE (u:User {name: $uid}) "
                "MERGE (u)-[r:HAS_LOG]->(l) "
                "RETURN l.id"
            )
            result = session.run(query, uid=uid, content=content, log_id=log_id, r_date=r_date, t_date=t_date)
            return result.single()['l.id']

        try:
            result_id = await self._execute_with_retry(_store_log, user_id, log_content, log_id, record_date, final_target_date)
            print(f"OK [WikiGraph] Log saved: {log_id} (User: {user_id}, RecordDate: {record_date}, TargetDate: {final_target_date})")
            return result_id
        except Exception as e:
            print(f"ERR [WikiGraph] Failed to save log: {e}")
            raise

    # =========================================================================
    # 5. Query user logs (purely by target_date)
    # =========================================================================
    async def get_user_logs(self, user_id: str, limit: int = 50, days: Optional[int] = None) -> str:
        def _fetch_logs(session, uid, lim, t_date_filter):
            # Exclude l.date; filter and query only by the l.target_date condition
            where_clauses = ["l.target_date IS NOT NULL"]
            if t_date_filter:
                where_clauses.append("l.target_date >= $t_date_filter")
            
            where_stmt = "WHERE " + " AND ".join(where_clauses)

            query = f"""
                MATCH (u:User {{name: $uid}})-[:HAS_LOG]->(l:Log)
                {where_stmt}
                RETURN l.target_date AS target_date,
                       substring(coalesce(l.content, ''), 0, 2000) AS content,
                       size(coalesce(l.content, '')) AS raw_len,
                       l.created_at AS created_at
                ORDER BY l.target_date DESC, l.created_at DESC
                LIMIT $lim
            """
            result = session.run(query, uid=uid, lim=lim, t_date_filter=t_date_filter)
            return list(result)

        try:
            t_date_filter = None
            if days is not None:
                t_date_filter = (datetime.now().date() - timedelta(days=days)).strftime("%Y-%m-%d")

            records = await self._execute_with_retry(_fetch_logs, user_id, limit, t_date_filter)

            if not records:
                print(f"WARN [WikiGraph] No logs found for user {user_id} with target_date filter")
                return ""

            logs_by_date = {}
            for record in records:
                t_date = record['target_date']
                content = record['content']
                if record['raw_len'] > 2000:
                    content += "..."
                
                if t_date not in logs_by_date:
                    logs_by_date[t_date] = []
                logs_by_date[t_date].append(content)

            sorted_dates = sorted(logs_by_date.keys(), reverse=True)

            formatted_logs = [
                f"## User Logs By Target Date (Total: {len(sorted_dates)} active days, {len(records)} entries)",
                ""
            ]

            for date_key in sorted_dates:
                formatted_logs.append(f"### Target Day: {date_key}")
                for i, content in enumerate(logs_by_date[date_key], 1):
                    formatted_logs.append(f"    {i}. {content}")
                formatted_logs.append("")

            result_text = "\n".join(formatted_logs)
            print(f"OK [WikiGraph] Retrieved {len(records)} logs for user {user_id}")
            return result_text

        except Exception as e:
            print(f"ERR [WikiGraph] Failed to fetch logs: {e}")
            return ""

    # =========================================================================
    # 6. Summary of recent N days of records (for Smart Assistant)
    # =========================================================================
    async def get_recent_summary(self, user_id: str, days: int = 7) -> str:
        from datetime import datetime, timedelta, timezone

        def _fetch_recent(session, uid, target_date, lim):
            query = (
                "MATCH (u:User {name: $uid})-[:HAS_LOG]->(l:Log) "
                "WHERE l.date >= $target_date "
                "RETURN l.date AS date, "
                "       substring(coalesce(l.content, ''), 0, 500) AS content, "
                "       size(coalesce(l.content, '')) AS raw_len "
                "ORDER BY l.date DESC, l.created_at DESC LIMIT $lim"
            )
            result = session.run(query, uid=uid, target_date=target_date, lim=lim)
            return list(result)

        try:
            target_date = (datetime.now(timezone.utc).date() - timedelta(days=days)).strftime("%Y-%m-%d")
            records = await self._execute_with_retry(_fetch_recent, user_id, target_date, 50)

            if not records:
                return ""

            lines = [f"## Recent {days} Days Summary (Since {target_date})", ""]

            for record in records:
                date = record['date']
                content = record['content']
                if record['raw_len'] > 500:
                    content += "..."
                lines.append(f"**{date}**: {content}")

            return "\n".join(lines)

        except Exception as e:
            print(f"ERR [WikiGraph] Failed to fetch recent summary: {e}")
            return ""