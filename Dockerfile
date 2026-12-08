FROM python:3.12-slim
WORKDIR /app
COPY meter.py server.py ./
RUN mkdir /data && chown -R 10001:10001 /data /app
USER 10001
ENV PULSE_DB=/data/pulse.sqlite PORT=8080
EXPOSE 8080
CMD ["python","-u","server.py"]
