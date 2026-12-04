# F12 variant "empty-catalog" (05 §6): the vendored productcatalogservice image, unchanged except
# for one line that replaces its product catalog with an empty one, so every product lookup fails.
# BASE is the vendored image (name@digest); CATALOG_DIR is that image's working directory, which
# lab/vlab/variants.py reads with `docker image inspect` before it builds and loads the image.
ARG BASE
FROM ${BASE}
ARG CATALOG_DIR
COPY products.json ${CATALOG_DIR}/products.json
