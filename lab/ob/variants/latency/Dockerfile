# F12 variant "latency" (05 §6): the vendored productcatalogservice image, unchanged except for one
# line that sets EXTRA_LATENCY, the delay Online Boutique's productcatalogservice adds to every
# product lookup. BASE is the vendored image (name@digest from lab/ob/overlay/kustomization.yaml).
# Built and loaded into kind by lab/vlab/variants.py under a neutral tag (05 §11).
ARG BASE
FROM ${BASE}
ARG EXTRA_LATENCY
ENV EXTRA_LATENCY=${EXTRA_LATENCY}
