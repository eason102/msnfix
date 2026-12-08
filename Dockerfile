FROM python:3.13-alpine
WORKDIR /app
COPY server.py .
EXPOSE 8090
CMD ["python", "server.py"]