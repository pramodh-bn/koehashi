# Hosting image for the web server (see RUN.md). Mock mode unless the variables say otherwise.
FROM python:3.13-slim
WORKDIR /srv
COPY app app
RUN mkdir runs && chown nobody runs
USER nobody
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "app.server", "--host", "0.0.0.0"]
