FROM python:3.11-slim

WORKDIR /app

# Large wheels (torch, CUDA runtime libraries) need long timeouts and retries.
ENV PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN pip install --no-cache-dir --upgrade pip

# YOLO runs on CPU by default (YOLO_DEVICE=cpu), so install CPU-only torch.  The
# default PyPI wheel pulls in the CUDA runtime, several GB, which likely exhausted the CI runner
# disk during the build.  torch and torchvision are installed first so pip does not
# replace them with the PyPI builds when it resolves requirements.txt.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision

COPY requirements.txt .
# ultralytics and mediapipe pull in non-headless OpenCV, which needs libGL.
# python:3.11-slim does not ship libGL, so keep only the headless build.
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y opencv-python opencv-contrib-python \
    && pip install --no-cache-dir --force-reinstall --no-deps opencv-python-headless==4.8.1.78

COPY app ./app
COPY .env.example .env

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
