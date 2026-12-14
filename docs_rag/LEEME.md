# Documentos del RAG

Aquí están los documentos que consulta el agente. `python -m ccf.rag.index` trocea e indexa los `.md`, `.txt`
y `.pdf` de esta carpeta (menos este fichero y `fuentes.json`).

- `reglamento_circulacion_ferroviaria_RD664-2015.pdf`: Reglamento de Circulación Ferroviaria, texto consolidado
  del BOE (última modificación de 12/07/2023). https://www.boe.es/buscar/act.php?id=BOE-A-2015-8042
- `reglamento_UE_2021-782_derechos_viajeros.pdf`: Reglamento (UE) 2021/782 de derechos de los viajeros de
  ferrocarril. https://www.boe.es/buscar/doc.php?id=DOUE-L-2021-80625
- `manual_actuacion_ejemplo.md`: manual de ejemplo hecho para el proyecto, no es oficial de Adif ni de Renfe.
  Relaciona cada tipo de alerta con lo que habría que hacer.

En `fuentes.json` está el título oficial de cada documento (es el que sale en las citas), de dónde se ha sacado
y sus condiciones de uso. Tanto el BOE como la UE permiten reutilizar los textos citando la fuente.

Los PDF se trocean por artículos o apartados numerados (por ejemplo "5.2.6.1. Avería en Paso a Nivel") guardando
la página, para poder citar algo como "Reglamento de Circulación Ferroviaria (RD 664/2015) - 5.2.6.1. Avería en
Paso a Nivel, pág. 155". Antes se quitan las cabeceras y pies de página. Los fragmentos muy largos se parten por
párrafos.

Para añadir otro documento basta con dejarlo aquí, añadirlo a `fuentes.json` y volver a indexar.
