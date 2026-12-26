@echo off
cd /d "%~dp0"
python -m pip install streamlit pandas requests beautifulsoup4 ddgs deep-translator python-whois
python -m streamlit run app.py
pause
