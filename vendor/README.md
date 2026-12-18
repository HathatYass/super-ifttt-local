# vendor/ (no versionado salvo este README)

`vendor/tesseract/` — Tesseract 5.x x64 para Windows (build UB Mannheim, Apache-2.0):

```
vendor/tesseract/
  tesseract.exe
  *.dll
  tessdata/spa.traineddata     (tessdata_fast, ~2 MB)
  tessdata/eng.traineddata     (tessdata_fast, ~4 MB)
```

Se copia tal cual a `{app}\tesseract`. El plugin OCR lo invoca como subproceso con
`TESSDATA_PREFIX={app}\tesseract\tessdata` (nunca se compila dentro del motor).
Incluir `LICENSE` de Tesseract en la carpeta y en el EULA.
