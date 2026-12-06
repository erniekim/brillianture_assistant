import requests
from typing import Optional, List, Dict
from geopy.geocoders import Nominatim

import i18n

class IntegratedPlaceExplorer:
    def __init__(self, naver_id: str = None, naver_secret: str = None, kakao_key: str = None):
        # API Keys
        self.naver_id = naver_id
        self.naver_secret = naver_secret
        self.kakao_key = kakao_key

        # OSM Nominatim (for overseas and fallback)
        self.geolocator = Nominatim(user_agent="ernie_place_agent_2026")
        
        # Headers
        self.naver_headers = {
            "X-Naver-Client-Id": naver_id,
            "X-Naver-Client-Secret": naver_secret
        } if naver_id else {}
        
        # Kakao header (set only when the key is present)
        self.kakao_headers = {
            "Authorization": f"KakaoAK {kakao_key}"
        } if kakao_key else {}
        
        self.osm_headers = {
            "User-Agent": "PlaceExplorerAgent/1.0",
            "Accept": "application/json"
        }

    def get_place_info(self, location_name: str) -> dict:
        """
        Unified interface for the LLM:
        1. Naver/Kakao (highest priority within Korea)
        2. Validation logic (filter cases where a Korean address matches a foreign landmark query)
        3. OSM (for overseas or when Korean data is unavailable)
        """
        print(i18n.localize(f"[*] '{location_name}' 분석 시작...", f"[*] Starting analysis of '{location_name}'..."))

        # --- Phase 1: Korea services (Naver & Kakao) ---
        if self.naver_id and self.kakao_key:
            korea_data = self._fetch_korea_data(location_name)
            
            # Validate result: check whether the Korean API result is appropriate (e.g., Eiffel Tower filtering)
            if korea_data and self._is_valid_korea_result(location_name, korea_data):
                return korea_data

        # --- Phase 2: Global service (OSM) ---
        print(i18n.localize("[!] 국내 데이터가 부적절하거나 부족합니다. OSM으로 전환합니다.", "[!] Domestic data is inadequate or insufficient. Switching to OSM."))
        osm_data = self._fetch_osm_data(location_name)
        
        if osm_data:
            return osm_data

        return {"error": i18n.localize("모든 검색 엔진에서 정보를 찾을 수 없습니다.", "Could not find information in any search engine."), "symbol": location_name}

    def _is_valid_korea_result(self, query: str, data: dict) -> bool:
        """Validate the appropriateness of Korean search results"""
        # 1. Exclude if a famous foreign landmark is in the query but the address is in Korea
        global_landmarks = ["에펠탑", "루브르", "자유의 여신상", "타임스퀘어", "에펠 탑"]
        if any(landmark in query for landmark in global_landmarks):
            # If a Korean place name is in the address, it is not a foreign landmark (to hand off to OSM)
            if any(k_loc in data['address'] for k_loc in ["인천", "서울", "경기", "대한민국"]):
                print(i18n.localize(f"[DEBUG] '{query}'는 해외 지명이지만 한국 주소({data['address']})가 검색되어 필터링합니다.", f"[DEBUG] '{query}' is a foreign place name but a Korean address ({data['address']}) was found; filtering it out."))
                return False
        
        # 2. Category filtering (exclude categories far from landmarks, such as clothing/fashion)
        invalid_categories = ["패션", "의류", "소매점", "쇼핑"]
        if any(cat in data.get('category', '') for cat in invalid_categories):
            print(i18n.localize(f"[DEBUG] 카테고리 부적절({data['category']})로 필터링합니다.", f"[DEBUG] Filtering out due to inappropriate category ({data['category']})."))
            return False
            
        return True

    def _fetch_korea_data(self, query: str) -> Optional[dict]:
        """Combine Naver search results with Kakao nearby information"""
        try:
            # 1. Naver place search
            n_url = "https://openapi.naver.com/v1/search/local.json"
            n_res = requests.get(n_url, headers=self.naver_headers, params={"query": query, "display": 1}).json()
            print(f"[DEBUG] Naver API Response: {n_res}")
            
            items = n_res.get("items")
            if not items: return None
            
            item = items[0]
            clean_title = item['title'].replace("<b>", "").replace("</b>", "")
            category = item.get('category', '')
            
            # 2. Kakao coordinates and nearby search
            k_url = "https://dapi.kakao.com/v2/local/search/keyword.json"
            k_res = requests.get(k_url, headers=self.kakao_headers, params={"query": clean_title, "size": 1}).json()
            print(f"[DEBUG] Kakao API Response: {k_res}")
            
            # On a Kakao auth error (NotAuthorizedError), return None to fall back to OSM
            if k_res.get('errorType') == 'NotAuthorizedError':
                print(i18n.localize("[DEBUG] Kakao API 인증 오류: '로컬' 서비스가 활성화되었는지 확인하세요.", "[DEBUG] Kakao API auth error: check whether the 'Local' service is enabled."))
                return None

            docs = k_res.get('documents')
            if not docs: return None
            
            lat, lng = docs[0]['y'], docs[0]['x']
            
            # 3. Kakao category search (restaurants/tourist attractions)
            nearby = self._search_kakao_category(lat, lng, "FD6") + self._search_kakao_category(lat, lng, "AT4")
            
            return {
                "name": clean_title,
                "address": item['address'],
                "category": category,
                "location": {"lat": float(lat), "lng": float(lng)},
                "nearby": nearby[:10],
                "source": "korea-local-api"
            }
        except Exception as e:
            print(f"[DEBUG] Korea API Error: {e}")
            return None

    def _search_kakao_category(self, lat: str, lng: str, code: str) -> List[Dict]:
        url = "https://dapi.kakao.com/v2/local/search/category.json"
        try:
            res = requests.get(url, headers=self.kakao_headers, params={
                "category_group_code": code, "x": lng, "y": lat, "radius": 2000, "size": 5
            }).json()
            return [{"name": d['place_name'], "category": d['category_name'].split('>')[-1].strip()} for d in res.get('documents', [])]
        except: return []

    def _fetch_osm_data(self, query: str) -> Optional[dict]:
        """OSM Overpass API for overseas regions"""
        try:
            # Obtain coordinates via Nominatim
            location = self.geolocator.geocode(query, language=i18n.localize("ko", "en"), timeout=10)
            if not location: return None
            
            lat, lon = location.latitude, location.longitude
            
            # Query nearby information via Overpass
            over_url = "https://overpass-api.de/api/interpreter"
            over_query = f"""
            [out:json][timeout:25];
            (node["amenity"~"restaurant|cafe|pub"](around:1500,{lat},{lon});
             node["tourism"~"attraction|viewpoint|museum"](around:2000,{lat},{lon}););
            out body 10;
            """
            res = requests.post(over_url, data={"data": over_query}, headers=self.osm_headers, timeout=15)
            if res.status_code != 200: return None
            
            elements = res.json().get('elements', [])
            nearby = [{"name": e.get("tags", {}).get("name", "Unknown"), 
                       "category": e.get("tags", {}).get("amenity") or e.get("tags", {}).get("tourism")} 
                      for e in elements if "tags" in e]

            return {
                "name": query,
                "address": location.address,
                "location": {"lat": lat, "lng": lon},
                "nearby": nearby,
                "source": "openstreetmap-global"
            }
        except Exception as e:
            print(f"[DEBUG] OSM Error: {e}")
            return None