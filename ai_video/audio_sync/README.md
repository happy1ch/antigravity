# Audio Sync & Mix

두 개의 오디오 파일(예: 반주/MR 트랙과 보컬 녹음 트랙)의 시간 싱크를 자동으로 분석해 정렬한 뒤, 하나의 스테레오 AAC(`.m4a`) 파일로 합치는 스크립트입니다.

## 주요 기능

1. **12-bin Chroma 기반 자동 싱크 분석 (`estimate_offset_seconds`)**
   - 두 트랙을 16 kHz 모노 WAV로 디코딩한 뒤 100 Hz ~ 1,500 Hz 대역의 12음계 크로마(Chroma) 특징을 추출합니다.
   - 타겟 트랙의 무음 구간을 제외한 활성 발성/연주 구간을 기준으로 교차 상관을 계산해 최적의 시간 오프셋(초)을 찾습니다.
2. **FFmpeg 믹싱 및 음량 밸런스 (`mix_audio_tracks`)**
   - 샘플레이트(`48,000 Hz`)와 채널(`stereo`)을 통일하고 계산된 오프셋만큼 `adelay`를 적용합니다.
   - 보컬 트랙에 80 Hz 하이패스 필터(`highpass=f=80`)를 적용해 저역대 잡음을 줄입니다.
   - 반주와 보컬의 볼륨 비율(`ref_volume=0.45`, `target_volume=0.95`)을 조정한 뒤, `alimiter=limit=0.92`를 거쳐 클리핑 없이 192 kbps AAC로 출력합니다.

## 요구 사항

- Python 3.10+
- `numpy`, `scipy`
- `ffmpeg` (시스템 PATH에 등록되어 있어야 함)

## 사용 예시

```bash
# 자동 싱크 분석 후 믹싱
python sync_and_mix.py backing_track.m4a vocal.m4a -o merged.m4a

# 수동 오프셋(+8.10초) 및 볼륨 지정
python sync_and_mix.py backing_track.m4a vocal.m4a -o merged.m4a --offset 8.10 --ref-vol 0.45 --target-vol 0.95
```
