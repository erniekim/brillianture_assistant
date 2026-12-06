# from shared_env import clientMlxStudio, MODEL_STUDIO
from google import genai
from dotenv import load_dotenv
import os
import json
from pydantic import BaseModel
from typing import Optional
from video_analyzer import analyze_golf_swing

import i18n

# Load credentials
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")


# 1. Define output structure (Pydantic model)
# This enforces that the model does not deviate from the JSON format.
class SwingPhases(BaseModel):
    backswing_top_frame: int
    impact_frame: int
    finish_frame: Optional[int]

class Analysis(BaseModel):
    rhythm: str
    weight_transfer: str
    wrist_path: str

class GolfSwingResult(BaseModel):
    swing_phases: SwingPhases
    analysis: Analysis
    score: int
    advice: str

def handle_swing_analysis(file_name: str) -> dict:
    # 2. Configure client (API key input)

    api_key=GEMINI_API_KEY

    if not api_key:
        return {
            "status": "error",
            "message": i18n.localize("API 키가 설정되지 않았습니다. 환경 변수를 확인하세요.", "API key is not set. Please check your environment variables.")
        }
    
    swing_data = analyze_golf_swing(file_name)
    
    client = genai.Client(api_key=api_key)
    
    # Set the model to use
    model_id = "gemini-3.1-flash-lite"

    # 3. Define prompt
    prompt = f"""
You are a top-tier PGA swing coach, the best professional swing coach who always delivers consistent scores and analysis.
Perform all analysis based on PGA Tour standard metrics. {i18n.output_language_directive()}
The analysis must include the phrase 'OO frame' for each relevant point, and as an expert you must include detailed analysis and advice for each point.
The advice must include an overall detailed analysis, specific advice, and specific drills (practice methods) for correction.

[Data Description]
The input JSON is [x, y] coordinate data for the hip, knee, and wrist.

[Analysis Guidelines]
1. Address: Based on the wrist coordinates of the initial frame.
2. Backswing top: The topmost f among points where the wrist y value decreased (rose) by 50% or more compared to the address.
3. Impact: The f where the wrist y value rapidly increased after the backswing top and reached the address height.
4. Rhythm: Analysis of the ratio of backswing (start to top) vs. downswing (top to impact) (PGA standard 3:1).
5. Weight Transfer: Check for sway/hang back via changes in the hip/knee x coordinates.

Data:
{json.dumps(swing_data)}
"""

    try:
        # 4. Call API (specify schema in Response Config)
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": GolfSwingResult, # Pass Pydantic model
                "temperature": 0.1,
            }
        )

        # 5. Return result (already parsed into an object)
        # Using .parsed gives direct access to the Pydantic object.
        result_data = response.parsed

        # 2. Call and handle structured response
        # Pass the Pydantic model to 'response_format'.
        # response = clientMlxStudio.chat.completions.parse(
        #     model=MODEL_STUDIO,
        #     messages=[
        #         {"role": "user", "content": prompt}
        #     ],
        #     response_format=GolfSwingResult, # Pass Pydantic model
        #     temperature=0.1,
        #     timeout=600
        # )

        # # 3. Return result
        # # Access the Pydantic object directly via response.choices[0].message.parsed.
        # result_data = response.choices[0].message.parsed

        return result_data.model_dump() # Convert to dictionary

    except Exception as e:
        print(f"Error analyzing swing with google-genai: {e}")
        return i18n.localize("분석 중 오류가 발생했습니다.", "An error occurred during analysis.")
    finally:
        if os.path.exists(file_name):
            os.remove(file_name)