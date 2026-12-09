Multi-format eval corpus (fictional company). Regenerate the PDF, XLSX, EML, PNG
and HTML with `python eval/corpus_multiformat/make_corpus.py`. The MP4 town hall
recording was synthesised with Piper TTS (en_US-lessac-medium) over the price-list
image; its script is in `townhall_script.txt`.

The eval loads these through connectors: a folder connector (PDF, XLSX, EML, PNG,
MP4) and a web connector for the press release served over HTTP.
