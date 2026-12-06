#!/bin/bash

export ENABLE_SPEND_LOGGING=false

# 의존성 설치
python3.12 -m venv venv
source venv/bin/activate
pip install --upgrade pip setuptools wheel
# uv 설치 (이미 있다면 생략)
pip install uv

# 2. 기존의 꼬인 패키지 강제 삭제
pip uninstall -y litellm crewai crewai-tools openai pydantic

# 3. 추천 조합으로 '한 번에' 설치 (uv가 최적의 의존성을 계산함)
# uv pip install "crewai==1.9.2" "crewai_tools==1.9.2" "litellm[proxy]>=1.80.0"
uv pip install \
  "openai>=1.0.0" \
  "pydantic>=2.0.0"

# uv로 설치 실행
uv pip install --no-cache -r requirements.txt

python3 chat_agent.py