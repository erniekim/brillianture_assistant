import cv2
from ultralytics import YOLO
import json

import i18n

def analyze_golf_swing(video_file):
    model = YOLO('yolo11n-pose.pt') 

    cap = cv2.VideoCapture(video_file)
    swing_data = []
    frame_count = 0

    print(i18n.localize("YOLO 분석 시작 ...", "Starting YOLO analysis ..."))

    # YOLO Pose keypoint indices (COCO standard)
    # 10: left wrist (left_wrist), 12: left hip (left_hip), 14: left knee (left_knee)
    # Use 9, 11, 13 for the right side.
    WRIST_IDX = 10 
    HIP_IDX = 12
    KNEE_IDX = 14

    while cap.isOpened():
        ret, frame = cap.read()
        if not ret: break

        # # Analyze every 2 frames (compute efficiency)
        # if frame_count % 2 == 0:
        #     # stream=True uses a generator for memory efficiency.
        results = model.predict(frame, verbose=False, conf=0.5) 
        
        for result in results:
            if result.keypoints is not None:
                # Get joint coordinates (x, y, confidence)
                # .xyn are coordinates normalized to 0~1 based on image size.
                knp = result.keypoints.xyn[0] 

                actual_frame_idx = int(cap.get(cv2.CAP_PROP_POS_FRAMES)) - 1
                
                # Check whether data was detected (0,0 means detection failed)
                if len(knp) > max(WRIST_IDX, HIP_IDX, KNEE_IDX):
                    data_point = {
                        "f": actual_frame_idx,
                        "hip": [round(float(knp[HIP_IDX][0]), 3), round(float(knp[HIP_IDX][1]), 3)],
                        "knee": [round(float(knp[KNEE_IDX][0]), 3), round(float(knp[KNEE_IDX][1]), 3)],
                        "wrist": [round(float(knp[WRIST_IDX][0]), 3), round(float(knp[WRIST_IDX][1]), 3)]
                    }
                    swing_data.append(data_point)

        frame_count += 1
        if frame_count % 100 == 0:
            print(i18n.localize(f"{frame_count} 프레임 처리 중...", f"Processing frame {frame_count}..."))

    cap.release()
    # print(swing_data)
    return swing_data

# 2. Get frame data from video (OpenCV)
def get_frame_bytes(video_path, frame_number):
    cap = cv2.VideoCapture(video_path)
    
    # 1. Jump a bit before the target frame (about 10 frames earlier)
    start_point = max(0, frame_number - 10)
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_point)
    
    # 2. Check current position
    current_f = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
    
    # 3. Read frame by frame to advance to the target frame (key step!)
    frame = None
    while current_f <= frame_number:
        ret, temp_frame = cap.read()
        if not ret: break
        if current_f == frame_number:
            frame = temp_frame
            break
        current_f += 1
        
    cap.release()
    
    if frame is not None:
        _, buffer = cv2.imencode('.jpg', frame)
        return buffer.tobytes()
    return None