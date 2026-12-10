@echo off
setlocal
set "FFMPEG=C:\Program Files\Bandaoke\FFmpeg\bin\ffmpeg.exe"
if not exist "%FFMPEG%" (echo FFmpeg not found at "%FFMPEG%" & pause & exit /b 1)
set "MEDIAMTX=C:\Program Files\Bandaoke\MediaMTX\mediamtx.exe"
if not exist "%MEDIAMTX%" (echo MediaMTX not found at "%MEDIAMTX%" & pause & exit /b 1)
echo MediaMTX installation found. Make sure the MediaMTX server window is already running.
echo Starting one 720p 30fps video-only H.264 Quick Sync publisher.
echo Ensure OBS Virtual Camera is running and MediaMTX is already started.
echo Closing this window with Ctrl+C stops the publisher.
"%FFMPEG%" -hide_banner -loglevel warning -nostdin -f dshow -rtbufsize 64M -i "video=OBS Virtual Camera" -an -vf "fps=30,scale=1280:720:flags=fast_bilinear,format=nv12" -c:v h264_qsv -global_quality 25 -g 30 -bf 0 -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/bandaoke
if errorlevel 1 (echo Publisher stopped with an error. Check OBS Virtual Camera and MediaMTX. & pause)
