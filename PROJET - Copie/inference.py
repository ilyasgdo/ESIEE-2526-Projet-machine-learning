# rfdetr_video_nano.py
import time
from pathlib import Path
import cv2
import numpy as np
import threading
import queue
from rfdetr import RFDETRNano    # classe pour la variante "Nano" (RF-DETR-N)
from rfdetr.util.coco_classes import COCO_CLASSES
import supervision as sv

VIDEO_PATH = str((Path(__file__).parent / "video.mp4").resolve())   
THRESH = 0.20              
USE_GPU = True             
OUTPUT_PATH = str(Path(VIDEO_PATH).with_name(Path(VIDEO_PATH).stem + "_annotated.mp4"))

def main():
    model = RFDETRNano()
    try:
        import torch
        device = "cuda" if USE_GPU and torch.cuda.is_available() else "cpu"
        try:
            torch.set_float32_matmul_precision('high')
        except Exception:
            pass
        try:
            if device == "cuda":
                torch.backends.cudnn.benchmark = True
        except Exception:
            pass
        try:
            model = model.to(device)
            model.eval()
        except Exception:
            pass
        if device == "cuda":
            model.optimize_for_inference(dtype=torch.float16)
            print("Device: CUDA, optimized fp16")
        else:
            model.optimize_for_inference(dtype=torch.float32)
            print("Device: CPU, optimized fp32")
        try:
            dummy = np.zeros((256, 256, 3), dtype=np.uint8)
            with torch.no_grad():
                with torch.cuda.amp.autocast(enabled=(device == "cuda"), dtype=torch.float16):
                    _ = model.predict(dummy, threshold=0.0)
        except Exception:
            pass
    except Exception as e:
        print("Optimize for inference skipped or failed:", e)

    cap = cv2.VideoCapture(VIDEO_PATH)
    if not cap.isOpened():
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            raise SystemExit(f"Cannot open video {VIDEO_PATH} or webcam")

    box_annotator = sv.BoxAnnotator()
    label_annotator = sv.LabelAnnotator()
    fps_avg = 0.0
    n = 0

    window_title = "RF-DETR-Nano - Detection"
    writer = None
    can_display = True
    fps_cap = cap.get(cv2.CAP_PROP_FPS)
    fps_cap = fps_cap if fps_cap and fps_cap > 0 else 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) if int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) > 0 else 0
    frame_idx = 0
    frame_queue = queue.Queue(maxsize=8)
    stop_reader = False

    def reader():
        while True:
            if stop_reader:
                break
            ret, f = cap.read()
            if not ret:
                frame_queue.put(None)
                break
            try:
                frame_queue.put(f, timeout=1.0)
            except Exception:
                pass

    reader_thread = threading.Thread(target=reader, daemon=True)
    reader_thread.start()

    writer_queue = queue.Queue(maxsize=32)
    writer_started = threading.Event()

    def writer_worker():
        local_writer = None
        while True:
            item = writer_queue.get()
            if item is None:
                break
            annotated_frame = item
            if local_writer is None:
                h, w = annotated_frame.shape[:2]
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                local_writer = cv2.VideoWriter(OUTPUT_PATH, fourcc, fps_cap, (w, h))
                writer_started.set()
            local_writer.write(annotated_frame)
        if local_writer is not None:
            local_writer.release()

    writer_thread = threading.Thread(target=writer_worker, daemon=True)
    writer_thread.start()

    try:
        cv2.namedWindow(window_title, cv2.WINDOW_NORMAL)
        cv2.setWindowProperty(window_title, cv2.WND_PROP_TOPMOST, 1)
    except Exception:
        pass

    print(f"Output will be saved to: {OUTPUT_PATH}")

    while True:
        frame = frame_queue.get()
        if frame is None:
            break

        t0 = time.time()

     
        frame_rgb = frame[:, :, ::-1].copy()

       
        try:
            import torch
            with torch.no_grad():
                with torch.cuda.amp.autocast(enabled=(device == "cuda"), dtype=torch.float16):
                    detections = model.predict(frame_rgb, threshold=THRESH)
        except Exception:
            detections = model.predict(frame_rgb, threshold=THRESH)

  
        labels = [
            f"{COCO_CLASSES[class_id]} {float(conf):.2f}"
            for class_id, conf in zip(detections.class_id, detections.confidence)
        ]

        annotated = frame.copy()
        annotated = box_annotator.annotate(annotated, detections)
        annotated = label_annotator.annotate(annotated, detections, labels)

        t1 = time.time()
        fps = 1.0 / (t1 - t0) if (t1 - t0) > 0 else 0.0
        n += 1
        frame_idx += 1
        fps_avg = (fps_avg * (n-1) + fps) / n

        progress_txt = f"Frame {frame_idx}"
        if total_frames > 0:
            pct = 100.0 * frame_idx / total_frames
            eta = (total_frames - frame_idx) / fps_avg if fps_avg > 0 else 0.0
            progress_txt = f"Frame {frame_idx}/{total_frames} ({pct:.1f}%) ETA {eta:.1f}s"
        cv2.putText(annotated, f"FPS: {fps:.1f} (avg {fps_avg:.1f})", (10,25),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,255,255), 2)
        cv2.putText(annotated, progress_txt, (10,55),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255,255,0), 2)

        if not writer_started.is_set():
            try:
                writer_started.wait(timeout=0.0)
            except Exception:
                pass

        if n == 1:
            try:
                cv2.imshow(window_title, annotated)
                cv2.waitKey(1)
            except Exception:
                can_display = False

        if can_display:
            cv2.imshow(window_title, annotated)
            if cv2.waitKey(1) & 0xFF == 27:
                break
        else:
            pass

        try:
            writer_queue.put(annotated, timeout=0.5)
        except Exception:
            pass

    cap.release()
    stop_reader = True
    try:
        writer_queue.put(None, timeout=1.0)
    except Exception:
        pass
    try:
        writer_thread.join(timeout=2.0)
    except Exception:
        pass
    if can_display:
        cv2.destroyAllWindows()

if __name__ == "__main__":
    main()
