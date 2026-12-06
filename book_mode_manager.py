from shared_env import *
import json
import re
import asyncio
import os
import i18n
from typing import Dict, Any, List
from chat_agent_tools import *


# =================================================================
# Book Mode: 250+ page book writing system
# =================================================================

BOOK_TOOL_MAP = {
     "safe_bash": safe_bash,
     "read_file": read_file,
     "write_file": write_file,
     "list_dir": list_dir,
     "web_search": web_search,
     "read_web": read_web,
     "get_wiki_detail": get_wiki_detail,
     "search_messages": google_tool.search_messages,
     "get_weather": get_weather.get_weather,
     "get_weekly_weather": get_weather.get_weekly_weather,
     "get_stock_summary": get_stock_summary,
     "get_place_info": place_explorer.get_place_info,
}

class BookModeManager:
    """
    사용자가 주제를 설정하면 250페이지 이상의 전문적인 책을 집필하는 관리자 클래스
    
    집필 파이프라인:
    1. Topic Analysis - 주제 분석 및 연구 방향 설정
    2. Deep Research - 웹 검색, 위키 참조를 통한 심층 연구
    3. Structure Design - 15-20개 챕터의 상세 목차 설계
    4. Chapter Writing - 각 챕터별 15-20페이지(약 15,000자) 집필
    5. Final Compilation -全书 통합 및 목차/부록 생성
    """
    
    def __init__(self, model_name=None, user_id="default"):
        self.model = model_name or get_agent_config("book").model
        self.user_id = user_id
        self.status_queue = None
        self.book_topic = ""
        self.book_title = ""
        self.chapters = []
        self.book_dir = ""
        self.total_pages = 0
        self.total_chars = 0
        
    def set_status_queue(self, q):
        self.status_queue = q
        
    def _add_log(self, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted_log = f"[{timestamp}] [BOOK] {message}"
        print(formatted_log)
        
        if self.status_queue:
            self.status_queue.put(formatted_log)
            
    def _get_book_directory(self, topic: str) -> str:
        """책 저장 디렉토리 생성"""
        # generate a safe folder name from the topic
        safe_topic = re.sub(r'[^\w\s-]', '', topic)[:50].replace(' ', '_')
        date_str = datetime.now().strftime("%Y%m%d")
        self.book_dir = f"storage/books/{safe_topic}_{date_str}"
        os.makedirs(self.book_dir, exist_ok=True)
        return self.book_dir
    
    async def write_complete_book(self, topic: str, llm_locks, server_name: str = None) -> Dict[str, Any]:
        """
        주제를 기반으로 250+ 페이지 책 전체를 집필
        
        Args:
            topic: 책의 주제 (예: "인공지능의 미래", "스타트업 성공 전략")
            llm_locks: LLM 프로세스 락
            server_name: 사용할 서버 이름
            
        Returns:
            책 집필 결과 정보
        """
        if server_name is None:
            server_name = get_agent_config("book").server_name
        self.book_topic = topic
        self._add_log(i18n.localize(f"📚 책 집필 시작: {topic}", f"📚 Starting book writing: {topic}"))
        
        # 1. prepare the book directory
        book_dir = self._get_book_directory(topic)
        
        try:
            # 2. step 1: analyze the topic and decide the book title
            self._add_log(i18n.localize("📖 단계 1/5: 주제 분석 및 책 제목 결정 중...", "📖 Step 1/5: Analyzing the topic and deciding the book title..."))
            book_concept = await self._analyze_topic_and_create_concept(llm_locks, server_name)
            self.book_title = book_concept['title']
            
            # 3. step 2: in-depth research
            self._add_log(i18n.localize("🔍 단계 2/5: 심층 연구 중...", "🔍 Step 2/5: Conducting in-depth research..."))
            research_results = await self._deep_research(topic, book_concept, llm_locks, server_name)
            
            # 4. step 3: design the detailed table of contents (15-20 chapters)
            self._add_log(i18n.localize("📋 단계 3/5: 상세 목차 설계 중...", "📋 Step 3/5: Designing the detailed table of contents..."))
            self.chapters = await self._design_chapter_structure(
                topic, book_concept, research_results, llm_locks, server_name
            )
            
            # 5. step 4: write each chapter (15-20 pages each)
            self._add_log(i18n.localize(f"✍️ 단계 4/5: {len(self.chapters)}개 챕터 집필 시작...", f"✍️ Step 4/5: Starting to write {len(self.chapters)} chapters..."))
            chapter_contents = []
            total_chars = 0
            
            for idx, chapter in enumerate(self.chapters, 1):
                self._add_log(i18n.localize(f"📝 챕터 {idx}/{len(self.chapters)} 집필 중: {chapter['title']}", f"📝 Writing chapter {idx}/{len(self.chapters)}: {chapter['title']}"))
                
                chapter_content = await self._write_single_chapter(
                    idx, chapter, book_concept, research_results, 
                    chapter_contents if idx > 1 else None,
                    llm_locks, server_name
                )
                
                # save the chapter file
                chapter_file = os.path.join(book_dir, f"chapter_{idx:02d}_{chapter['title']}.md")
                with open(chapter_file, "w", encoding="utf-8") as f:
                    f.write(chapter_content)
                
                chapter_chars = len(chapter_content)
                total_chars += chapter_chars
                chapter_pages = max(15, chapter_chars // 1000)  # about 1000 chars = 1 page
                
                chapter_contents.append({
                    "index": idx,
                    "title": chapter['title'],
                    "content": chapter_content,
                    "chars": chapter_chars,
                    "pages": chapter_pages,
                    "file": chapter_file
                })
                
                self._add_log(i18n.localize(f"✅ 챕터 {idx} 완료 ({chapter_chars}자, 약 {chapter_pages}페이지)", f"✅ Chapter {idx} complete ({chapter_chars} chars, about {chapter_pages} pages)"))
                await asyncio.sleep(5)  # prevent API overload
            
            # 6. step 5: final compilation
            self._add_log(i18n.localize("📚 단계 5/5: 최종 통합 및 출판 준비 중...", "📚 Step 5/5: Final compilation and publication preparation..."))
            final_book = await self._compile_final_book(
                book_concept, self.chapters, chapter_contents, book_dir
            )
            
            self.total_pages = sum(c['pages'] for c in chapter_contents)
            self.total_chars = total_chars
            
            result = {
                "status": "completed",
                "title": self.book_title,
                "topic": topic,
                "chapters": len(self.chapters),
                "total_pages": self.total_pages,
                "total_chars": self.total_chars,
                "book_dir": book_dir,
                "final_file": os.path.join(book_dir, "complete_book.md")
            }
            
            self._add_log(i18n.localize(f"🎉 책 집필 완료! 총 {self.total_pages}페이지, {self.total_chars}자", f"🎉 Book writing complete! {self.total_pages} pages, {self.total_chars} chars in total"))
            return result
            
        except Exception as e:
            self._add_log(i18n.localize(f"❌ 책 집필 중 오류: {str(e)}", f"❌ Error while writing the book: {str(e)}"))
            return {
                "status": "failed",
                "error": str(e),
                "book_dir": book_dir
            }
    
    async def _analyze_topic_and_create_concept(self, llm_locks, server_name: str) -> Dict[str, Any]:
        """주제를 분석하여 책의 개념(제목, 대상독자, 집필의도)을 생성"""
        
        prompt = f"""You are a planner and editor of bestselling books.

Topic: {self.book_topic}

Based on the topic above, plan a professional standalone book. You MUST answer in the following JSON format:

```json
{{
  "title": "Book title (engaging and professional)",
  "subtitle": "Subtitle (optional)",
  "target_readers": "Description of the target readers",
  "purpose": "Purpose of writing and the key message the book conveys",
  "key_themes": ["Key theme 1", "Key theme 2", "Key theme 3"],
  "tone": "Tone of the book (e.g. professional yet accessible, academic yet practical)"
}}
```

Notes:
1. The title should attract the reader's interest while also showing professionalism.
2. {i18n.output_language_directive()}
3. Strictly follow the JSON format.
"""
        
        async with self.llm_locks[server_name](llm_locks[server_name]):
            response = await chat_with_fresh_client(
                messages=[{"role": "user", "content": prompt}],
                model=self.model
            )
        
        message_content = response['message']['content']
        
        # extract JSON
        json_match = re.search(r'```json\s*(.*?)\s*```', message_content, re.DOTALL)
        if json_match:
            return json.loads(json_match.group(1))
        
        # if no JSON block, try parsing directly
        json_match = re.search(r'\{.*\}', message_content, re.DOTALL)
        if json_match:
            return json.loads(json_match.group())
        
        # Fallback
        return {
            "title": f"{self.book_topic} 완전 가이드",
            "subtitle": "",
            "target_readers": "일반 독자",
            "purpose": f"{self.book_topic}에 대한 종합적인 이해 제공",
            "key_themes": [self.book_topic],
            "tone": "전문적이지만 접근성 있는"
        }
    
    async def _deep_research(self, topic: str, book_concept: Dict, llm_locks, server_name: str) -> str:
        """
        주제를 기반으로 심층 연구 수행
        웹 검색, 위키 참조 등을 활용
        """
        self._add_log(i18n.localize("🔍 웹 검색을 통한 연구 시작...", "🔍 Starting research through web search..."))
        
        # research agent system prompt
        research_system_prompt = f"""You are a research expert writing a book titled {book_concept['title']}.

Key themes of the book: {', '.join(book_concept.get('key_themes', [topic]))}
Target readers: {book_concept.get('target_readers', 'general readers')}

Your mission:
1. Use the `web_search` tool to search for the latest information, statistics, and cases related to the topic.
2. Use the `read_web` tool to read detailed content from reliable sources.
3. Use the `get_wiki_detail` tool to reference relevant wiki knowledge.
4. Synthesize all research results into a detailed research report.

Research directions:
- Latest trends and statistical data
- Real cases and success/failure stories
- Expert opinions and theories
- Practical tips and guidelines

Notes:
- Perform at least 5 searches.
- Use only reliable sources.
- {i18n.output_language_directive()}
"""
        
        research_task = f"""
Conduct in-depth research for the book {book_concept['title']}.

Topic: {topic}
Purpose of writing: {book_concept.get('purpose', '')}

Research the following items in detail:
1. Background and history of the topic
2. Latest trends and developments
3. Key concepts and theories
4. Real-world case studies
5. Expert opinions and predictions
6. Practical methods of application

Write the research results as a detailed report.
"""
        
        # run the research agent
        research_result, _ = await run_agent_autonomus_scheduled(
            user_input=research_task,
            history=[{"role": "system", "content": research_system_prompt}],
            model=self.model,
            user_id=self.user_id
        )
        
        self._add_log(i18n.localize("✅ 연구 완료", "✅ Research complete"))
        return research_result
    
    async def _design_chapter_structure(self, topic: str, book_concept: Dict, 
                                        research_results: str, llm_locks, server_name: str) -> List[Dict]:
        """
        15-20개 챕터의 상세 목차 설계
        각 챕터는 15-20페이지(약 15,000-20,000자) 분량
        """
        
        prompt = f"""You are a professional book table-of-contents designer.

Book title: {book_concept['title']}
Topic: {topic}
Target readers: {book_concept.get('target_readers', 'general readers')}
Purpose of writing: {book_concept.get('purpose', '')}

Research results summary:
{research_results[:3000]}

Based on the information above, design a detailed table of contents with 18 chapters.

Since each chapter will be about 15-20 pages (15,000-20,000 characters), 
it must include detailed subsections that can hold sufficient content.

You MUST answer in the following JSON format:

```json
{{
  "chapters": [
    {{
      "number": 1,
      "title": "Chapter 1: Introduction - Why XXX",
      "description": "Summary of the content covered in this chapter",
      "sections": [
        {{
          "title": "1.1 Background and Necessity",
          "key_points": ["Point 1", "Point 2", "Point 3"]
        }},
        {{
          "title": "1.2 Problem Definition",
          "key_points": ["Point 1", "Point 2"]
        }}
      ]
    }},
    // ... 18 chapters
  ]
}}
```

Table-of-contents design principles:
1. Introduction (chapters 1-2) -> Main body (chapters 3-16) -> Conclusion (chapters 17-18) structure
2. Each chapter should be independent while maintaining an overall flow
3. A balance of theory -> cases -> practice
4. A structure that lets readers understand step by step

Notes:
- Design exactly 18 chapters.
- Each chapter must include at least 3-5 sections.
- Strictly follow the JSON format.
"""
        
        async with self.llm_locks[server_name](llm_locks[server_name]):
            response = await chat_with_fresh_client(
                messages=[{"role": "user", "content": prompt}],
                model=self.model
            )
        
        message_content = response['message']['content']
        
        # extract JSON
        json_match = re.search(r'```json\s*(.*?)\s*```', message_content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(1))
            return data.get('chapters', [])
        
        json_match = re.search(r'\{.*\}', message_content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group())
            return data.get('chapters', [])
        
        # Fallback - default 18 chapters
        return self._generate_default_chapters(topic, book_concept)
    
    def _generate_default_chapters(self, topic: str, book_concept: Dict) -> List[Dict]:
        """기본 18개 챕터 구조 (Fallback)"""
        return [
            {
                "number": 1,
                "title": f"서론: 왜 {topic}인가",
                "description": "책의 배경과 목적, 독자에게 전달할 메시지",
                "sections": [
                    {"title": "1.1 이 책이 쓰인 이유", "key_points": ["배경", "목적", "의의"]},
                    {"title": "1.2 대상 독자", "key_points": ["누구를 위한 책인가", "어떤 도움을 주는가"]},
                    {"title": "1.3 이 책의 구성", "key_points": ["각 장의 내용 소개", "읽는 방법"]}
                ]
            },
            {
                "number": 2,
                "title": f"{topic}의 이해",
                "description": "기본 개념과 정의",
                "sections": [
                    {"title": "2.1 정의와 범위", "key_points": ["什么是", "무엇은 아님"]},
                    {"title": "2.2 핵심 개념", "key_points": ["기본 용어", "핵심 원리"]},
                    {"title": "2.3 관련 개념과의 관계", "key_points": ["비교", "연관성"]}
                ]
            },
            {
                "number": 3,
                "title": f"{topic}의 역사와 발전",
                "description": "과거에서 현재까지의 발전 과정",
                "sections": [
                    {"title": "3.1 초기 단계", "key_points": ["기원", "초기 형태"]},
                    {"title": "3.2 발전 과정", "key_points": ["주요 전환점", "진화"]},
                    {"title": "3.3 현재 상태", "key_points": ["현재 상황", "주요 특징"]}
                ]
            },
            {
                "number": 4,
                "title": f"{topic}의 핵심 원리",
                "description": "기본 원리와 메커니즘",
                "sections": [
                    {"title": "4.1 기본 원리", "key_points": ["원리 1", "원리 2"]},
                    {"title": "4.2 작동 메커니즘", "key_points": ["과정", "결과"]},
                    {"title": "4.3 주요 이론", "key_points": ["이론 1", "이론 2"]}
                ]
            },
            {
                "number": 5,
                "title": f"{topic}의 최신 트렌드",
                "description": "2024-2026년의 최신 동향",
                "sections": [
                    {"title": "5.1 기술 트렌드", "key_points": ["트렌드 1", "트렌드 2"]},
                    {"title": "5.2 시장 트렌드", "key_points": ["시장 동향", "수요 변화"]},
                    {"title": "5.3 사회적 영향", "key_points": ["긍정적 영향", "부정적 영향"]}
                ]
            },
            {
                "number": 6,
                "title": "성공 사례 연구 1",
                "description": "대표적인 성공 사례 분석",
                "sections": [
                    {"title": "6.1 사례 소개", "key_points": ["배경", "주체"]},
                    {"title": "6.2 성공 요인", "key_points": ["요인 1", "요인 2"]},
                    {"title": "6.3 배울 점", "key_points": ["교훈 1", "교훈 2"]}
                ]
            },
            {
                "number": 7,
                "title": "성공 사례 연구 2",
                "description": "두 번째 성공 사례 분석",
                "sections": [
                    {"title": "7.1 사례 소개", "key_points": ["배경", "주체"]},
                    {"title": "7.2 성공 요인", "key_points": ["요인 1", "요인 2"]},
                    {"title": "7.3 배울 점", "key_points": ["교훈 1", "교훈 2"]}
                ]
            },
            {
                "number": 8,
                "title": "실패 사례에서 배우기",
                "description": "실패 사례 분석과 교훈",
                "sections": [
                    {"title": "8.1 실패 사례 소개", "key_points": ["배경", "결과"]},
                    {"title": "8.2 실패 요인", "key_points": ["요인 1", "요인 2"]},
                    {"title": "8.3 교훈", "key_points": ["배울 점 1", "배울 점 2"]}
                ]
            },
            {
                "number": 9,
                "title": f"{topic}의 실용적 적용 1",
                "description": "실무에 적용하는 방법",
                "sections": [
                    {"title": "9.1 준비 단계", "key_points": ["준비 1", "준비 2"]},
                    {"title": "9.2 실행 단계", "key_points": ["단계 1", "단계 2"]},
                    {"title": "9.3 평가 단계", "key_points": ["지표 1", "지표 2"]}
                ]
            },
            {
                "number": 10,
                "title": f"{topic}의 실용적 적용 2",
                "description": "고급 적용 방법",
                "sections": [
                    {"title": "10.1 고급 기법", "key_points": ["기법 1", "기법 2"]},
                    {"title": "10.2 최적화", "key_points": ["방법 1", "방법 2"]},
                    {"title": "10.3 사례", "key_points": ["사례 1", "사례 2"]}
                ]
            },
            {
                "number": 11,
                "title": f"{topic}과 다른 분야의 융합",
                "description": "크로스 도메인 적용",
                "sections": [
                    {"title": "11.1 관련 분야 1", "key_points": ["연관성", "적용"]},
                    {"title": "11.2 관련 분야 2", "key_points": ["연관성", "적용"]},
                    {"title": "11.3 융합의 가능성", "key_points": ["기회", "도전"]}
                ]
            },
            {
                "number": 12,
                "title": f"{topic}의 경제적 영향",
                "description": "경제적 가치와 시장 분석",
                "sections": [
                    {"title": "12.1 시장 규모", "key_points": ["현재", "예상"]},
                    {"title": "12.2 산업 영향", "key_points": ["직접 영향", "간접 영향"]},
                    {"title": "12.3 투자 기회", "key_points": ["분야 1", "분야 2"]}
                ]
            },
            {
                "number": 13,
                "title": f"{topic}의 사회적 영향",
                "description": "사회에 미치는 영향",
                "sections": [
                    {"title": "13.1 긍정적 영향", "key_points": ["영향 1", "영향 2"]},
                    {"title": "13.2 부정적 영향", "key_points": ["문제 1", "문제 2"]},
                    {"title": "13.3 윤리적 고려", "key_points": ["윤리 1", "윤리 2"]}
                ]
            },
            {
                "number": 14,
                "title": f"{topic}의 법적·정책적 측면",
                "description": "법규와 정책",
                "sections": [
                    {"title": "14.1 현재 법규", "key_points": ["법 1", "법 2"]},
                    {"title": "14.2 정책 동향", "key_points": ["정책 1", "정책 2"]},
                    {"title": "14.3 향후 전망", "key_points": ["예상 1", "예상 2"]}
                ]
            },
            {
                "number": 15,
                "title": f"{topic}의 글로벌 동향",
                "description": "세계 각국의 상황",
                "sections": [
                    {"title": "15.1 미국", "key_points": ["상황", "특징"]},
                    {"title": "15.2 유럽", "key_points": ["상황", "특징"]},
                    {"title": "15.3 아시아", "key_points": ["상황", "특징"]}
                ]
            },
            {
                "number": 16,
                "title": f"{topic}의 미래 전망",
                "description": "5-10년 후의 모습",
                "sections": [
                    {"title": "16.1 단기 전망", "key_points": ["1-2년", "3-5년"]},
                    {"title": "16.2 중장기 전망", "key_points": ["5-10년", "10년 이상"]},
                    {"title": "16.3 시나리오", "key_points": ["낙관적", "비관적", "현실적"]}
                ]
            },
            {
                "number": 17,
                "title": "실전 가이드: 시작하는 방법",
                "description": "독자가 바로 시작할 수 있는 가이드",
                "sections": [
                    {"title": "17.1 첫 단계", "key_points": ["준비", "실행"]},
                    {"title": "17.2 학습 로드맵", "key_points": ["초급", "중급", "고급"]},
                    {"title": "17.3 추천 자료", "key_points": ["책", "웹사이트", "커스"]}
                ]
            },
            {
                "number": 18,
                "title": "결론: 우리의 미래",
                "description": "책의 요약과 미래 메시지",
                "sections": [
                    {"title": "18.1 주요 내용 요약", "key_points": ["점 1", "점 2", "점 3"]},
                    {"title": "18.2 핵심 메시지", "key_points": ["메시지 1", "메시지 2"]},
                    {"title": "18.3 독자에게", "key_points": ["마무리 메시지", "행동 촉구"]}
                ]
            }
        ]
    
    async def _write_single_chapter(self, chapter_num: int, chapter: Dict, 
                                     book_concept: Dict, research_results: str,
                                     previous_chapters: List[Dict] | None,
                                     llm_locks, server_name: str) -> str:
        """
        단일 챕터 집필 (15-20페이지, 약 15,000-20,000자)
        """
        
        # summary of previous chapters (continuity)
        previous_summary = ""
        if previous_chapters:
            previous_summary = "\n\n".join([
                f"Chapter {c['index']}, {c['title']}: (completed)" 
                for c in previous_chapters[-3:]  # reference only the last 3 chapters
            ])
        
        # agent system prompt for chapter writing
        chapter_system_prompt = f"""You are a professional writer of the book "{book_concept['title']}".

Book information:
- Title: {book_concept['title']}
- Target readers: {book_concept.get('target_readers', 'general readers')}
- Tone: {book_concept.get('tone', 'professional yet accessible')}
- Purpose of writing: {book_concept.get('purpose', '')}

Your mission:
- Write Chapter {chapter_num}, "{chapter['title']}".
- You MUST write rich content of at least 15,000 characters (about 15-20 pages).
- Each section must be at least 2,000 characters.

Writing rules:
1. Use Markdown format.
2. Start each section with a ## header.
3. Include concrete examples, data, and cases.
4. Use language that is easy for readers to understand.
5. If an academic citation is needed, mark it as [source].
6. Never summarize; write in as much detail as possible.
7. Include real cases or numeric data in each section.

Research materials:
{research_results[:5000]}

Previous chapter summary:
{previous_summary}

Current chapter structure:
{json.dumps(chapter, ensure_ascii=False, indent=2)}
"""
        
        chapter_task = f"""
Write Chapter {chapter_num}, "{chapter['title']}".

Key content: {chapter.get('description', '')}

Section structure:
{chr(10).join([f"- {s['title']}: {', '.join(s.get('key_points', []))}" for s in chapter.get('sections', [])])}

Requirements:
1. Write at least 15,000 characters in total
2. At least 2,000 characters per section
3. Include concrete examples and data
4. Practical content that readers can apply immediately
5. Connect naturally with the previous chapters

You MUST write in Markdown format.
"""
        
        # run the chapter writing agent
        chapter_content, _ = await run_agent_autonomus_scheduled(
            user_input=chapter_task,
            history=[{"role": "system", "content": chapter_system_prompt}],
            model=self.model,
            user_id=self.user_id
        )
        
        # length check - write more if too short
        if len(chapter_content) < 10000:
            self._add_log(i18n.localize(f"⚠️ 챕터 {chapter_num} 분량 부족({len(chapter_content)}자) - 추가 집필 중...", f"⚠️ Chapter {chapter_num} is too short ({len(chapter_content)} chars) - writing additional content..."))
            additional_content = await self._expand_chapter(
                chapter_num, chapter, chapter_content, book_concept, llm_locks, server_name
            )
            chapter_content = chapter_content + additional_content
        
        return chapter_content
    
    async def _expand_chapter(self, chapter_num: int, chapter: Dict,
                               current_content: str, book_concept: Dict,
                               llm_locks, server_name: str) -> str:
        """챕터 분량이 부족할 때 추가 내용을 집필"""
        
        expand_prompt = f"""You are the author of the book "{book_concept['title']}".

The current length of Chapter {chapter_num}, "{chapter['title']}", is insufficient.
Based on the current content ({len(current_content)} characters), write an additional 5,000 characters or more.

Current content:
{current_content[:3000]}

Additional writing guidelines:
1. Write new content that does not overlap with the existing content.
2. Add concrete cases, data, and statistics.
3. Add practical tips and guides for readers.
4. Cite relevant research results or expert opinions.

Write in Markdown format.
"""
        
        async with self.llm_locks[server_name](llm_locks[server_name]):
            response = await chat_with_fresh_client(
                messages=[{"role": "user", "content": expand_prompt}],
                model=self.model
            )
        
        return response['message']['content']
    
    async def _compile_final_book(self, book_concept: Dict, chapters: List[Dict],
                                   chapter_contents: List[Dict], book_dir: str) -> str:
        """
       全书 통합: 표지, 목차, 본문, 부록, 색인
        """
        
        # cover
        cover = f"""
# {book_concept['title']}

{book_concept.get('subtitle', '')}

---

**저자**: AI Book Writer
**발행일**: {datetime.now().strftime('%Y년 %m월 %d일')}
**대상 독자**: {book_concept.get('target_readers', '일반 독자')}

---
"""
        
        # table of contents
        toc = "\n# 목차\n\n"
        for chapter in chapter_contents:
            toc += f"- **제{chapter['index']}장 {chapter['title']}** (약 {chapter['pages']}페이지)\n"
            # add section info
            if chapters and chapter['index'] - 1 < len(chapters):
                for section in chapters[chapter['index'] - 1].get('sections', []):
                    toc += f"  - {section['title']}\n"
            toc += "\n"
        
        # combine body
        body = "\n\n" + cover + "\n\n" + toc + "\n\n---\n\n"
        
        for chapter in chapter_contents:
            body += f"\n\n# 제{chapter['index']}장 {chapter['title']}\n\n"
            body += chapter['content']
            body += "\n\n---\n\n"
        
        # appendix
        appendix = f"""
# 부록

## 이 책에 사용된 참고 자료

이 책은 다음과 같은 자료를 참고하여 집필되었습니다:
- 웹 검색을 통한 최신 정보
- 위키백과 등 공개 지식 베이스
- 관련 분야 전문가의 연구 결과

## 용어 설명

책에서 사용된 주요 용어들의 설명을 정리했습니다.

## 색인

(주요 키워드와 페이지 번호)

---

**© {datetime.now().strftime('%Y')} AI Book Writer. All rights reserved.**
"""
        
        final_book = body + appendix
        
        # save the final book file
        final_file = os.path.join(book_dir, "complete_book.md")
        with open(final_file, "w", encoding="utf-8") as f:
            f.write(final_book)
        
        # save metadata
        metadata = {
            "title": book_concept['title'],
            "subtitle": book_concept.get('subtitle', ''),
            "topic": self.book_topic,
            "chapters": len(chapters),
            "total_pages": sum(c['pages'] for c in chapter_contents),
            "total_chars": sum(c['chars'] for c in chapter_contents),
            "created_at": datetime.now().isoformat(),
            "chapter_files": [c['file'] for c in chapter_contents]
        }
        
        metadata_file = os.path.join(book_dir, "book_metadata.json")
        with open(metadata_file, "w", encoding="utf-8") as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)
        
        return final_book

async def run_agent_autonomus_scheduled(user_input: str, history: list, model, user_id):
    # print(f"🌟 Claude Integrated Agent (Model: {MODEL})")
    # print("Commands: /exit, /clear, /context\n")
    
    # history: List[Dict] = []
    now = datetime.now()
    current_date_str = now.strftime("%Y-%m-%d (%A) %H:%M:%S")
    
    # 1. load previous memory and set system prompt
    mem_context = await ChatMemory.load_context(user_id, user_input)
    # Current Context: {mem_context}
    system_prompt = f"""You are a professional AI agent for Ernie and Rachel.
Current Time: {current_date_str}
Current Context: {mem_context}

Rules:
1. ReAct Mode: Think (internal) -> Call Tools -> Observe -> Final Answer.
2. Continuity: Refer to MEMORY.md and TOPICS.md to understand the project state.
3. Language: {i18n.output_language_directive()} Keep technical logs in English.
4. Saving Records: When writing reports, manuscripts, guides, or any results that need to be archived (specifically under the storage/ subfolder), you MUST call the `write_file` tool to save them. All files MUST be saved as Markdown files (with a `.md` extension) for consistency and formatting. Do not save them as `.docx` or other non-text formats. If you cannot call the tool natively, format your request as a JSON code block in your message body exactly as:
```json
{{
"tool_name": "write_file",
"params": {{
    "path": "storage/.../filename.md",
    "content": "..."
}}
}}
```
Do not just output text claiming that you saved it without invoking the tool.
"""

    # while True:
    # user_input = input("\n👤 Ernie > ").strip()
    if not user_input: return
    if user_input.lower() in ["/exit", "quit"]: return
    if user_input == "/context":
        print(await ChatMemory.load_context(user_id, user_input))
        return

    history.append({"role": "user", "content": user_input})
    used_tools_in_session = []

    # Tool Call Loop
    while True:
        messages = [{"role": "system", "content": system_prompt}] + history[-MAX_HISTORY:]
        response = await chat_with_fresh_client(
            messages=messages,
            model=model
        )

        # print(f"🌟 [Agent Debug] Raw Response: {response}")
        
        msg = response['message']
        content = msg.get('content', '')

        def repair_and_load_json(json_str):
            """부서진 JSON 문자열을 최대한 복구하여 파싱을 시도하는 헬퍼 함수"""
            json_str = json_str.strip()
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                # step 1: avoid errors from unescaped control chars (\n, \t, etc.)
                try:
                    # strict=False allows unescaped control chars inside strings
                    return json.loads(json_str, strict=False)
                except json.JSONDecodeError:
                    pass
                
                # step 2: handle cases where newlines inside strings break parsing
                try:
                    # safely escape newlines inside JSON key/value pairs
                    # careful not to break valid JSON structure
                    fixed_str = re.sub(r'(?<=[:",\s])"\s*\n', '"', json_str)
                    return json.loads(fixed_str, strict=False)
                except json.JSONDecodeError as je:
                    print(f"⚠️ [Error] Final JSON parsing failed: {je}")
                    return None

        if not msg.get("tool_calls") and content:
            # 1. search for ```json ``` block first
            json_match = re.search(r'```json\s*(.*?)\s*```', content, re.DOTALL)
            extracted_json = None
            
            if json_match:
                extracted_json = repair_and_load_json(json_match.group(1))
            
            # 2. if no block or parsing fails, try matching outermost { }
            if not extracted_json:
                # match up to the last '}' to capture complete JSON
                json_match = re.search(r'(\{.*?\})', content, re.DOTALL)
                if json_match:
                    extracted_json = repair_and_load_json(json_match.group(1))
                
                # 3. if the above regex fails, try parsing the whole content as JSON
                if not extracted_json:
                    extracted_json = repair_and_load_json(content)

            # 4. validate and convert the extracted JSON into a tool call
            if extracted_json and isinstance(extracted_json, dict):
                tool_name = extracted_json.get("tool_name") or extracted_json.get("name")
                params = extracted_json.get("params") or extracted_json.get("arguments") or extracted_json
                
                if isinstance(tool_name, str) and tool_name.strip():
                    if isinstance(params, dict):
                        # filter reserved words
                        params = {k: v for k, v in params.items() if k not in ["tool_name", "name", "params", "arguments"]}
                    
                    msg["tool_calls"] = [{
                        "type": "function",
                        "function": {
                            "name": tool_name.strip(),
                            "arguments": params # change to json.dumps(params) if backend expects a JSON string
                        }
                    }]
                    print(f"🎯 [Fix] Recovered and converted the '{tool_name}' tool call from the body text.")

        tool_calls = msg.get("tool_calls") if isinstance(msg, dict) else getattr(msg, "tool_calls", None)
        
        if not tool_calls:
            print(f"🤖 ChatAgent > {msg['content']}")
            history.append(msg)
            # record memory after session ends
            # await ChatMemory.write_log(user_input, msg['content'], used_tools_in_session, user_id)
            # await summary_queue.put((user_id, user_input, msg['content'], used_tools_in_session))
            # break
            return msg['content'], history
        
        # tool execution step
        history.append(msg)
        for tool in tool_calls:
            # normalize tool data extraction
            if hasattr(tool, "function"):
                t_name = tool.function.name
                t_args = tool.function.arguments
            else:
                t_name = tool["function"]["name"]
                t_args = tool["function"]["arguments"]

            used_tools_in_session.append(t_name)
            print(f"🔧 [Action] {t_name}({t_args})")

            try:
                if t_name in BOOK_TOOL_MAP:
                    target_func = BOOK_TOOL_MAP[t_name]
                    
                    # 1. extract function parameter info
                    sig = inspect.signature(target_func)
                    valid_params = sig.parameters.keys()
                    
                    # 2. check if the function accepts **kwargs
                    has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                    
                    # 3. filter to arguments the function actually accepts
                    if not has_kwargs:
                        # without **kwargs, keep only params matching defined names
                        filtered_args = {k: v for k, v in t_args.items() if k in valid_params}
                    else:
                        # with **kwargs, passing all arguments is safe
                        filtered_args = t_args
                    try:
                        result = target_func(**filtered_args)
                    except Exception as e:
                        result = f"Error during execution: {str(e)}"
                else: 
                    result = "Error: Tool not found."
                
                # # tool execution
                # result = TOOL_MAP[t_name](**t_args) if t_name in TOOL_MAP else "Error: Tool not found."
                # print(f"📤 [Observation] {str(result)[:150]}...")
                
                # add tool result (Ollama requires role: 'tool' and a name field)
                history.append({
                    "role": "tool",
                    "name": t_name,
                    "content": str(result)
                })
            except TypeError as e:
                # when argument composition is invalid (the error currently occurring)
                result = f"Error: Invalid arguments for {t_name}. Details: {e}"
                print(f"❌ [Argument Error] {t_name}: {e}")
            except Exception as e:
                # all other exception cases
                result = f"Error: {str(e)}"
                print(f"❌ [Tool Error] {t_name}: {e}")

# =================================================================
# standalone execution
# =================================================================

async def run_book_mode(topic: str, user_id: str = "default", llm_locks = None):
    """
    Book 모드 스탠드얼론 실행
    
    Args:
        topic: 책의 주제
        user_id: 사용자 ID
        llm_locks: LLM 락 (None이면 새로 생성)
    """
    
    if llm_locks is None:
        llm_locks = {
            "studio": asyncio.Lock()
        }
    
    manager = BookModeManager(user_id=user_id)
    result = await manager.write_complete_book(topic, llm_locks)
    
    return result


if __name__ == "__main__":
    # for testing
    async def main():
        result = await run_book_mode("인공지능의 미래와 인간의 역할")
        print(f"Result: {json.dumps(result, ensure_ascii=False, indent=2)}")
    
    asyncio.run(main())