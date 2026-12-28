@echo off
cd /d <KB_DIR>/scripts\llama_b12973
llama-server.exe -m "<LLM_MODELS>\Granite-4.0-H-Small-GGUF\granite-4.0-h-small-UD-Q4_K_XL.gguf" --alias granite4 --host 127.0.0.1 --port 18102 -ngl 99 --n-cpu-moe 28 -c 8192 -np 1 -ctk q8_0 -ctv q8_0 --flash-attn on --jinja > <WB_ROOT>\logs\llm.log 2>&1