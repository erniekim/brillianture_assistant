import json
import os
import time
import urllib.request
import urllib.parse
import websocket
from typing import Dict, Any, List, Union
from gtts import gTTS
from moviepy import ImageClip, AudioFileClip, concatenate_videoclips, CompositeAudioClip

import i18n


class ComfyVideoTool:
    """Video and TTS-synced video production tool class that the Telegram agent can call via the ComfyUI API"""

    def __init__(self, server_address: str = "localhost:8188", min_delay_sec: float = 1.0, ws_timeout: float = 360.0):
        self.server_address = server_address
        self.min_delay_sec = min_delay_sec
        self.ws_timeout = ws_timeout
        self.last_call_time = 0.0

    def _apply_rate_limit(self):
        """Interval control to prevent API overload"""
        elapsed_time = time.time() - self.last_call_time
        if elapsed_time < self.min_delay_sec:
            time.sleep(self.min_delay_sec - elapsed_time)
        self.last_call_time = time.time()

    def _queue_prompt(self, prompt_workflow: Dict[str, Any]) -> Dict[str, Any]:
        """Queue a workflow job in ComfyUI"""
        self._apply_rate_limit()
        data = {"prompt": prompt_workflow}
        req = urllib.request.Request(
            f"http://{self.server_address}/prompt",
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read().decode("utf-8"))

    def _get_history(self, prompt_id: str) -> Dict[str, Any]:
        """Fetch generated file information (history) after a ComfyUI job completes"""
        req = urllib.request.Request(f"http://{self.server_address}/history/{prompt_id}")
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read().decode("utf-8"))

    def _download_image(self, filename: str, subfolder: str, folder_type: str, save_dir: str, prefix: str = "") -> str:
        """Download images generated on another Mac (remote server) locally (prevents filename collisions)"""
        params = urllib.parse.urlencode({
            "filename": filename,
            "subfolder": subfolder,
            "type": folder_type
        })
        url = f"http://{self.server_address}/view?{params}"
        
        saved_filename = f"{prefix}_{filename}" if prefix else filename
        save_path = os.path.join(save_dir, saved_filename)
        
        with urllib.request.urlopen(url) as response, open(save_path, "wb") as f:
            f.write(response.read())
        return save_path

    def _run_comfy_generation(self, prompt_text: str, output_dir: str, index: int = 0, workflow_path: str = "workflow_api.json") -> bool:
        """Generate an image via the ComfyUI API and save it locally"""
        if not os.path.exists(workflow_path):
            raise FileNotFoundError(i18n.localize(f"ComfyUI API 워크플로우 파일({workflow_path})을 찾을 수 없습니다.", f"ComfyUI API workflow file ({workflow_path}) not found."))

        with open(workflow_path, "r", encoding="utf-8") as f:
            workflow = json.load(f)

        if "30:19" in workflow and "inputs" in workflow["30:19"]:
            workflow["30:19"]["inputs"]["value"] = f"{prompt_text}, cinematic lighting, high quality"

        client_id = "telegram_agent_video_client"
        ws = websocket.WebSocket()
        try:
            ws.connect(f"ws://{self.server_address}/ws?clientId={client_id}")
            ws.settimeout(self.ws_timeout)
            
            response = self._queue_prompt(workflow)
            prompt_id = response.get("prompt_id")

            while True:
                out = ws.recv()
                if isinstance(out, str):
                    message = json.loads(out)
                    msg_type = message.get("type")
                    data = message.get("data", {})

                    if msg_type == "status":
                        exec_info = data.get("status", {}).get("exec_info", {})
                        if exec_info.get("queue_remaining") == 0:
                            history_data = self._get_history(prompt_id)
                            if prompt_id in history_data:
                                break
            
            history_data = self._get_history(prompt_id)
            if prompt_id in history_data:
                outputs = history_data[prompt_id].get("outputs", {})
                for node_id, node_output in outputs.items():
                    if "images" in node_output:
                        for image_info in node_output["images"]:
                            self._download_image(
                                filename=image_info["filename"],
                                subfolder=image_info["subfolder"],
                                folder_type=image_info["type"],
                                save_dir=output_dir,
                                prefix=f"scene_{index}"
                            )
        except Exception as e:
            print(i18n.localize(f"ComfyUI 실행 및 다운로드 중 오류 발생: {e}", f"Error occurred while running and downloading from ComfyUI: {e}"))
            return False
        finally:
            ws.close()

        return True

    def _generate_tts(self, text: str, output_path: str, lang: str = "en") -> str:
        """Convert text to an audio file (.mp3) using gTTS"""
        tts = gTTS(text=text, lang=lang)
        tts.save(output_path)
        return output_path

    def _create_video_with_tts_sync(self, asset_dir: str, scene_data: List[Dict[str, str]], output_video_path: str, fps: int = 24) -> str:
        """Create a video clip by synchronizing each scene's generated image with the TTS audio duration"""
        clips = []

        for idx, scene in enumerate(scene_data):
            # Find image file
            img_prefix = f"scene_{idx}_"
            img_files = [os.path.join(asset_dir, f) for f in os.listdir(asset_dir) if f.startswith(img_prefix) and f.lower().endswith((".png", ".jpg", ".jpeg"))]
            
            if not img_files:
                raise Exception(i18n.localize(f"{idx+1}번째 장면의 이미지 파일을 찾을 수 없습니다.", f"Image file for scene {idx+1} not found."))
            
            img_path = img_files[0]
            audio_path = scene.get("audio_path")

            if audio_path and os.path.exists(audio_path):
                audio_clip = AudioFileClip(audio_path)
                duration = audio_clip.duration  # Match TTS audio duration
            else:
                duration = 3.0  # Default 3 seconds when no audio
                audio_clip = None

            # Create image clip and set audio
            image_clip = ImageClip(img_path).with_duration(duration)
            if audio_clip:
                image_clip = image_clip.with_audio(audio_clip)

            clips.append(image_clip)

        # Concatenate all scene clips sequentially
        final_clip = concatenate_videoclips(clips, method="compose")
        final_clip.write_videofile(
            output_video_path, codec="libx264", audio_codec="aac", fps=fps, logger=None
        )
        
        # Release resources
        final_clip.close()
        return output_video_path

    def create_subscriber_video_from_prompts(self, scenes_json_str: str, output_filename: str = "subscriber_video.mp4") -> str:
        """[Subscriber video production tool] Render a synchronized video from image prompts and a TTS script list"""
        try:
            if isinstance(scenes_json_str, str):
                scenes = json.loads(scenes_json_str)
            else:
                scenes = scenes_json_str

            if not isinstance(scenes, list) or len(scenes) == 0:
                return json.dumps({"error": i18n.localize("장면 데이터 목록이 올바른 리스트 형태가 아닙니다.", "The scene data list is not in a valid list format.")}, ensure_ascii=False)

            asset_dir = "./agent_generated_assets"
            os.makedirs(asset_dir, exist_ok=True)

            # Clean up existing temporary files
            for f in os.listdir(asset_dir):
                if f.endswith((".png", ".jpg", ".jpeg", ".mp3")):
                    os.remove(os.path.join(asset_dir, f))

            scene_processing_data = []

            # Generate image and TTS per scene
            for idx, scene in enumerate(scenes):
                prompt = scene.get("prompt")
                narration = scene.get("narration")

                print(i18n.localize(f"[{idx+1}/{len(scenes)}] 장면에 대한 ComfyUI 이미지 생성 요청: {prompt}", f"[{idx+1}/{len(scenes)}] Requesting ComfyUI image generation for scene: {prompt}"))
                success = self._run_comfy_generation(prompt, asset_dir, index=idx)
                if not success:
                    return json.dumps({"error": i18n.localize(f"프롬프트 {idx+1}번 처리 중 ComfyUI 실행 오류 발생", f"ComfyUI execution error occurred while processing prompt {idx+1}")}, ensure_ascii=False)

                # Generate TTS audio file
                audio_path = os.path.join(asset_dir, f"scene_{idx}_narration.mp3")
                print(i18n.localize(f"[{idx+1}/{len(scenes)}] 장면 TTS 음성 생성 중...", f"[{idx+1}/{len(scenes)}] Generating TTS audio for scene..."))
                self._generate_tts(narration, audio_path, lang=i18n.localize("ko", "en"))  # Change language setting as needed (e.g., 'ko')

                scene_processing_data.append({
                    "audio_path": audio_path
                })

            # Render video based on audio duration
            output_path = os.path.abspath(output_filename)
            final_video = self._create_video_with_tts_sync(asset_dir, scene_processing_data, output_path)

            return json.dumps({
                "status": "success",
                "message": i18n.localize("TTS와 동기화된 영상이 성공적으로 제작되었습니다.", "The video synchronized with TTS was created successfully."),
                "video_path": final_video
            }, ensure_ascii=False)

        except Exception as e:
            return json.dumps({
                "status": "error",
                "message": i18n.localize(f"영상 및 TTS 파이프라인 실행 중 예외 발생: {str(e)}", f"Exception occurred while running the video and TTS pipeline: {str(e)}")
            }, ensure_ascii=False)
        
    def generate_single_image(self, prompt_text: str, output_filename: str = None) -> Dict[str, Any]:
        """[Single image production tool] Generate an image with ComfyUI from a user prompt and return the saved path"""
        try:
            asset_dir = "./agent_generated_assets"
            os.makedirs(asset_dir, exist_ok=True)

            # Set prefix
            timestamp = int(time.time())
            prefix = f"user_img_{timestamp}"

            print(i18n.localize(f"ComfyUI 이미지 생성 요청: {prompt_text}", f"Requesting ComfyUI image generation: {prompt_text}"))
            success = self._run_comfy_generation(prompt_text, asset_dir, index=timestamp)
            if not success:
                return {"status": "error", "message": i18n.localize("ComfyUI 실행 중 오류가 발생했습니다.", "An error occurred while running ComfyUI.")}

            # Find newly generated image file
            img_files = [
                os.path.join(asset_dir, f) for f in os.listdir(asset_dir) 
                if f.startswith(f"scene_{timestamp}_") and f.lower().endswith((".png", ".jpg", ".jpeg"))
            ]

            if not img_files:
                return {"status": "error", "message": i18n.localize("생성된 이미지 파일을 찾을 수 없습니다.", "Could not find the generated image file.")}

            saved_image_path = os.path.abspath(img_files[0])
            
            # Rename if custom filename specified
            if output_filename:
                target_path = os.path.abspath(output_filename)
                os.rename(saved_image_path, target_path)
                saved_image_path = target_path

            return {
                "status": "success",
                "message": i18n.localize("이미지가 성공적으로 생성되었습니다.", "The image was created successfully."),
                "image_path": saved_image_path
            }

        except Exception as e:
            return {
                "status": "error",
                "message": i18n.localize(f"이미지 파이프라인 실행 중 예외 발생: {str(e)}", f"Exception occurred while running the image pipeline: {str(e)}")
            }


if __name__ == "__main__":
    print(i18n.localize("=== ComfyUI + TTS 영상 제작 툴 테스트 시작 ===", "=== Starting ComfyUI + TTS video production tool test ==="))
    tool = ComfyVideoTool(server_address="mac-studio.local:8188")
    
    # Pass per-scene image prompts and narration (script) as structured data
    # -*- coding: utf-8 -*-

    test_scenes = [
        {
            "prompt": (
                "A full-body, cinematic side-profile shot of a professional 30-year-old male golfer, built with an athletic "
                "physique. He is standing on a perfectly manicured teeing ground of a prestigious golf course at sunrise. "
                "He is in a textbook address posture, knees slightly flexed, spine straight, holding a driver with both "
                "hands. His gaze is fixed forward toward an unseen fairway. He wears a navy blue polo shirt, tailored khaki "
                "pants, and a white golf glove. The background is a rolling, lush green landscape with distant cypress trees "
                "and a golden-orange sky. Anatomically correct hands and club grip. 8k resolution, photorealistic, dramatic "
                "backlight highlighting his form."
            ),
            "narration": "A great golf swing begins on the teeing ground with a solid and balanced address. Keep your posture relaxed and ready."
        },
        {
            "prompt": (
                "A dynamic, cinematic side-profile shot of the professional 30-year-old male golfer, wearing the same navy "
                "blue polo and khaki pants from image_0.png. He is at the precise peak of his backswing. His shoulders are "
                "fully rotated, his spine angle is perfectly maintained, and the driver shaft is positioned horizontally over "
                "his right shoulder. His body is coiled, ready to release. The camera is slightly lower, emphasizing the "
                "power position. The background features the expansive fairway and distant clubhouse under a bright morning "
                "sky. Anatomically correct hands and club grip. High-speed action, 8k, photorealistic, sharp focus on the "
                "golfer."
            ),
            "narration": "During the backswing, turn your shoulders smoothly while maintaining your spine angle to store power."
        },
        {
            "prompt": (
                "An ultra high-speed, freeze-frame action shot of the same male golfer from image_0.png and image_1.png, "
                "captured at the exact moment of impact on the teeing ground. His body weight has shifted to the left "
                "foot, and his hips are fully open towards the target. The club face is striking the golf ball, causing "
                "the ball to compress slightly and a small explosion of grass and sand to erupt. His arms are in perfect "
                "extension through the ball. The background is a majestic golf course landscape with sparkling water hazards "
                "in the mid-ground. Anatomically correct hands. 8k, photorealistic, dramatic spotlight effect on the "
                "impact zone."
            ),
            "narration": "At impact, transfer your weight firmly to your front foot and release through the ball with full extension."
        },
        {
            "prompt": (
                "A statuesque, full-body side-profile shot of the same 30-year-old male golfer on the teeing ground, now "
                "holding a balanced and complete follow-through pose. His body is fully rotated towards the target, "
                "belt buckle facing down the fairway, and the driver clubhead points gracefully towards the sky in the "
                "direction of the shot. He has a composed, satisfied expression. The scene is bathed in warm, golden hour "
                "sunlight (around 6 PM), casting long shadows and creating lens flare. The background showcases a "
                "breathtaking coastal golf course view under a vibrant orange-pink sky. Anatomically correct hands. 8k, "
                "photorealistic, soft and warm cinematic lighting."
            ),
            "narration": "Finally, finish with a balanced and complete follow-through facing your target. Consistency is key to a beautiful swing."
        }
    ]
    # test_scenes = [
    #     {
    #         "prompt": "A futuristic cyberpunk city at night with neon lights",
    #         "narration": "Welcome to the future. A cyberpunk city glowing brightly in the dark night."
    #     },
    #     {
    #         "prompt": "A lone detective walking down a rainy alleyway",
    #         "narration": "A lone detective walks down a cold, rainy alleyway, searching for clues."
    #     },
    #     {
    #         "prompt": "Close-up of a glowing holographic interface in a dark room",
    #         "narration": "Suddenly, a glowing holographic interface reveals secrets hidden in the dark."
    #     }
    # ]
    
    scenes_json = json.dumps(test_scenes, ensure_ascii=False)
    
    print(i18n.localize(f"전송할 테스트 데이터:\n{json.dumps(test_scenes, indent=2, ensure_ascii=False)}", f"Test data to send:\n{json.dumps(test_scenes, indent=2, ensure_ascii=False)}"))
    start_time = time.time()
    result = tool.create_subscriber_video_from_prompts(
        scenes_json_str=scenes_json,
        output_filename="test_tts_video.mp4"
    )
    end_time = time.time()
    
    print(i18n.localize("\n=== 테스트 결과 요약 ===", "\n=== Test Result Summary ==="))
    print(i18n.localize(f"소요 시간: {end_time - start_time:.2f}초", f"Elapsed time: {end_time - start_time:.2f}s"))
    
    res_dict = json.loads(result)
    print(json.dumps(res_dict, indent=2, ensure_ascii=False))