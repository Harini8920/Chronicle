        for page in index_reader.pages:
            writer.add_page(page)

        for event_buffer in generated_reports:
            event_buffer.seek(0)
            event_reader = PdfReader(event_buffer)

            for page in event_reader.pages:
                writer.add_page(page)

        # Preserve all original historical event pages.
        # The original index is excluded.
        for page in master_reader.pages[1:]:
            writer.add_page(page)

        with output_path.open("wb") as output_file:
            writer.write(output_file)

        return FileResponse(
            output_path,
            filename=output_path.name,
            media_type="application/pdf",
        )

    # ========================================================
    # DOCX EXPORT
    # ========================================================

    document = Document()

    document.add_heading("CHRONICLE", 0)
    document.add_paragraph("AR/VR CLUB — EVENT REPORT")

    document.add_heading("Contents", 1)

    for number, event in enumerate(events, 1):
        document.add_paragraph(
            f"{number}. {event.title} — {event.event_date}"
        )

    for event in events:
        document.add_page_break()
        document.add_heading(event.title, 0)

        if event.historical:
            document.add_paragraph(
                "Historical source: original master PDF, pages "
                f"{event.source_page_start}–{event.source_page_end}. "
                "The original formatted pages are preserved in the PDF export."
            )
            continue

        fields = [
            ("Date", event.event_date),
            ("Time", event.start_time),
            ("Venue", event.venue),
            ("Participants", event.participants),
            ("Resource persons", event.resource_persons),
            ("Overview", event.description),
            ("Objective", event.objective),
            ("Activities", event.activities),
            ("Outcomes", event.outcomes),
            ("Highlights", event.highlights),
        ]

        for label, value in fields:
            if value:
                document.add_heading(label, 2)
                document.add_paragraph(str(value))

        event_assets = (
            s.query(Asset)
            .filter_by(event_id=event.id)
            .all()
        )

        for asset in event_assets:
            image_path = UPLOAD_DIR / asset.stored_name

            if (
                image_path.is_file()
                and image_path.suffix.lower()
                in [".png", ".jpg", ".jpeg"]
            ):
                try:
                    document.add_picture(
                        str(image_path),
                        width=inch * 5,
                    )
                except Exception:
                    continue

    document.save(output_path)

    return FileResponse(
        output_path,
        filename=output_path.name,
        media_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
    )


# ============================================================
# FRONTEND HOSTING
# ============================================================

frontend = Path(
    os.getenv(
        "FRONTEND_DIST",
        "../frontend/dist",
    )
)

if frontend.exists():
    app.mount(
        "/",
        StaticFiles(
            directory=str(frontend),
            html=True,
        ),
        name="frontend",
    )
