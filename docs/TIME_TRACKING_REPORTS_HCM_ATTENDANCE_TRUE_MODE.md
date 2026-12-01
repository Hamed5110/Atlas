# Reports → HCM Attendance — true-mode V&V

**Verdict:** GREEN

- Probe API: `http://127.0.0.1:3390` (fresh uvicorn; :3389 held by protected PID 2264)
- OpenAPI hcm-attendance: yes
- Detail HTTP 200
- PDF HTTP 200 bytes=47059
- XLSX HTTP 200

PDF engine: Paragraph wrap + proportional Name/Reporting To widths (no overlap).
UI: Reports catalog tile `hcm-attendance` deployed.
