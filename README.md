# Thermal Monitoring System

산업용 다관절 로봇의 이상 발열을 조기에 감지하여 예방 정비(Predictive Maintenance)를 지원하는 관리자 전용 웹 관제 시스템입니다. FLIR A50 Bi-spectrum 카메라의 열화상 이미지를 분석하여 로봇 과열 상태를 모니터링하고, 상태 변화 시 Telegram 알림을 전송하는 구성을 가상 데이터로 재현합니다.

> 현재 웹은 실제 카메라 대신 가상 Snapshot과 온도 행렬 결과를 사용합니다. 카메라 IP, 열화상 원본 데이터, Telegram Token은 포함하지 않습니다.

## 시스템 개요

```text
FLIR A50
  → REST Snapshot
  → Temperature Matrix (.npy)
  → ROI 설정
  → 온도 분석 (min / mean / P95 / max)
  → Threshold 판단
  → Overlay
  → Telegram 알림
```

## 웹에서 구현된 기능

- 관리자 단일 계정 로그인과 CSRF 보호
- 로그인 화면의 계정 정보 비노출
- FLIR A50 단일 카메라 10초 Snapshot 시뮬레이션
- 로봇 ROI와 베이스·어깨·손목 모터의 온도 Overlay
- min, mean, P95, max 온도 통계
- P95 기준 Normal → Warning → Critical 상태 머신
- 상태 변화 이벤트 및 Telegram 전송 시뮬레이션
- 10분 알림 쿨다운
- 온도 추세 그래프와 Warning·Critical 기준선
- 경고 이력 확인 처리
- 기준 온도·상승 폭·쿨다운 설정
- 장비, 처리 파이프라인, MVP 진행 상황과 보안 정책 화면
- SQLite 이력 저장과 반응형 관제 UI

## 사용 장비

| 항목 | 내용 |
|---|---|
| 카메라 | FLIR A50 Bi-spectrum (Thermal + Visible) |
| Thermal 해상도 | 640 × 480 |
| RGB 해상도 | 2592 × 1944 |
| 데이터 수집 주기 | 10초 Snapshot |

## 온도 판정 방식

노이즈에 민감한 단일 최고 온도 대신 ROI의 95th percentile 온도(P95)를 상태 판정에 사용합니다.

```python
p95_temp = np.percentile(roi, 95)

if p95_temp >= baseline + critical_delta:
    status = "critical"
elif p95_temp >= baseline + warning_delta:
    status = "warning"
else:
    status = "normal"
```

기본 설정은 기준 온도에 `15°C`가 더해지면 Warning으로 판단합니다. Threshold 화면에서 기준 온도, Warning·Critical 상승 폭과 Telegram 쿨다운을 변경할 수 있습니다.

## 알림 규칙

| 상태 | 메시지 | 전송 정보 |
|---|---|---|
| Normal | 없음 | - |
| Warning | 상태 변화 시 전송 | Robot ID, P95·최고 온도, 발생 시간, Overlay |
| Critical | 상태 변화 시 전송 | Robot ID, P95·최고 온도, 발생 시간, Overlay |

동일 상태의 연속 전송을 막기 위해 기본 10분 쿨다운을 사용합니다. 실제 Telegram Bot API 호출은 아직 포함하지 않았으며 웹에서는 전송 상태만 시뮬레이션합니다.

## 프로젝트 구조

```text
thermal-monitoring-web/
├─ app.py                    Flask, SQLite, 인증, API, 가상 분석 데이터
├─ requirements.txt          Python 의존성
├─ instance/monitoring.db    실행 시 자동 생성, Git 제외
├─ static/
│  ├─ css/style.css          산업용 관제 UI와 반응형 디자인
│  ├─ images/                가상 열화상 이미지
│  └─ js/app.js              10초 Snapshot, Overlay, 그래프
├─ templates/
│  ├─ login.html             관리자 로그인
│  ├─ dashboard.html         실시간 통합 관제
│  ├─ cameras.html           FLIR A50 카메라
│  ├─ camera_detail.html     ROI·온도 상세
│  ├─ alerts.html            상태 변화·Telegram 이력
│  ├─ settings.html          Threshold 설정
│  └─ system_info.html       장비·아키텍처·로드맵·보안
└─ tests/test_app.py         인증, 계정, API, 시스템 화면 테스트
```

분석팀의 원본 프로젝트는 다음과 같은 파이프라인 파일로 구성됩니다.

```text
project/
├─ capture.py               FLIR A50 Thermal + RGB 캡처
├─ thermal_utils.py         Planck 변환과 온도 추출
├─ metadata.py              CSV 메타데이터
├─ checking.py              데이터셋 무결성 검사·복구
├─ calibration.py           Thermal-RGB Homography
├─ product_design.md        제품 설계 계획
├─ experiment_config.json   실험 설정
└─ thermal_dataset/         JPG, NPY, Visual, metadata.csv
```

## 실행 방법

Python 3.11 이상이 필요합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

브라우저에서 <http://127.0.0.1:5000>을 엽니다. 관리자 계정 정보는 로그인 화면이나 문서에 표시하지 않습니다.

운영 환경에서는 환경변수로 관리자 암호의 해시를 교체할 수 있습니다.

```powershell
$env:ADMIN_PASSWORD_HASH="안전하게 생성한 Werkzeug 비밀번호 해시"
$env:SECRET_KEY="충분히 긴 무작위 세션 키"
python app.py
```

## 자동 테스트

```powershell
python -m unittest discover -s tests -v
```

## 완료된 분석 프로젝트 작업

1. FLIR A50 Thermal + RGB 이미지 10초 간격 캡처와 네트워크 오류 처리
2. Radiometric JPEG Raw Thermal Image 추출 및 Planck 온도 변환
3. 환경 파라미터를 반영한 `(H, W)` float32 온도 행렬 생성
4. JPG·NPY 파일쌍과 min·max·mean 메타데이터 관리
5. 누락 NPY 복구와 고아 파일 정리를 포함한 무결성 검사
6. Thermal-RGB 대응점 기반 Homography 캘리브레이션
7. normal 조건 데이터셋 수집

## 개발 로드맵

### Phase 1 — MVP

| 작업 | 상태 | 설명 |
|---|---|---|
| ROI 설정 자동화 | 계획 | Homography 기반 Thermal ROI 자동 매핑 |
| 온도 분석 | 계획 | max, mean, P95 계산 |
| Threshold | 검토 중 | 기준 온도 + 상승 폭 |
| 상태 머신 | 프로토타입 | Normal → Warning → Critical |
| Overlay | 프로토타입 | 과열 위치와 온도 레이블 |
| Telegram | 시뮬레이션 | 상태 변화·10분 쿨다운 |
| 이력 관리 | 프로토타입 | 온도 추세와 이벤트 저장 |

### Phase 2 — 고도화

- Robot Detection AI와 Anomaly Detection
- 다중 카메라·다중 로봇
- RTSP 스트리밍과 카메라 제조사 확장

### Phase 3 — 예지보전

- 부품 단위 진단
- 예지보전 알고리즘
- 클라우드 연동
- AI 기반 이상 패턴 분석

## 기술 스택

| 구분 | 기술 |
|---|---|
| 웹 | Flask, HTML, CSS, JavaScript, SQLite |
| 분석 언어 | Python 3.12 |
| 이미지 처리 | OpenCV, Pillow |
| 수치 연산 | NumPy |
| 데이터 | JPEG, NPY, CSV, JSON |
| 통신 | REST API |
| 알림 | Telegram Bot API |
| 카메라 | FLIR A50 Bi-spectrum |

## 보안 및 개인정보 규칙

- `thermal_dataset/`: 이미지, 온도 행렬, 메타데이터 외부 공유 금지
- 카메라 IP: 코드와 화면에 노출하지 않고 사설망 사용
- Telegram Bot Token / Chat ID: 환경변수로 분리
- `thermal_to_rgb.npy`: 저장소 외부에서 관리
- 관리자 비밀번호: 평문으로 코드·화면·README에 저장하지 않음

```gitignore
/thermal_dataset
/thermal_to_rgb.npy
/test.py
/.vscode
/**/__pycache__
```

## 라이선스

Private — All rights reserved.
