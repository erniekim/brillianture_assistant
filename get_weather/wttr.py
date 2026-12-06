"""
Wttr Provider
wttr.in 무료 API를 사용하는 날씨 제공자 (API key 불필요)
"""

import requests

import i18n


class WttrProvider:
    """wttr.in 기반 날씨 조회 제공자"""

    BASE_URL = "https://wttr.in"

    def get_weather(self, city: str) -> dict:
        """
        wttr.in API를 사용하여 지정 도시의 현재 날씨 정보를 조회합니다.

        Args:
            city: 조회할 도시 이름

        Returns:
            날씨 정보 딕셔너리 또는 에러 딕셔너리
        """
        url = f"{self.BASE_URL}/{city}?format=j1&lang={i18n.localize('ko', 'en')}"

        try:
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()

            current = data.get("current_condition", [{}])[0]

            weather_info = {
                "city": self._extract_city_name(data, city),
                "temperature": f"{current.get('temp_C', 'N/A')}°C",
                "feels_like": f"{current.get('FeelsLikeC', 'N/A')}°C",
                "humidity": f"{current.get('humidity', 'N/A')}%",
                "wind": f"{current.get('windspeedKmph', 'N/A')} km/h ({current.get('dir', 'N/A')})",
                "condition": current.get("weatherDesc", [{}])[0].get("value", "N/A"),
                # "raw": str(data),
            }
            return weather_info

        except requests.exceptions.RequestException as e:
            return {"error": i18n.localize(f"wttr.in API 요청 실패: {e}", f"wttr.in API request failed: {e}"), "city": city}
        except (KeyError, IndexError) as e:
            return {"error": i18n.localize(f"wttr.in 응답 파싱 실패: {e}", f"Failed to parse wttr.in response: {e}"), "city": city}

    @staticmethod
    def _extract_city_name(data: dict, default: str) -> str:
        """응답에서 도시 이름을 추출합니다."""
        try:
            nearest_area = data.get("nearest_area", [{}])[0]
            area_name_list = nearest_area.get("areaName", [{}])
            if area_name_list:
                return area_name_list[0].get("value", default)
        except (IndexError, AttributeError):
            pass
        return default
