{{/*
Minimum icm-webadapter version supporting robots.txt delivery by the application server
(ICM_ROBOTS_ENABLED / ICM_ROBOTS_SERVERGROUP).
*/}}
{{- define "icm-web.robots.minWebadapterVersion" -}}
2.11.0
{{- end -}}

{{/*
Fails rendering if webadapter.robots.source=applicationServer is combined with an
intershophub/icm-webadapter image older than the minimum version. Only the official image with
a plain semantic version tag is checked: custom repositories, digests and non-semver tags
(e.g. latest) cannot be verified and are accepted.
*/}}
{{- define "icm-web.robots.checkWebadapterVersion" -}}
{{- if eq .Values.webadapter.robots.source "applicationServer" -}}
{{- $image := .Values.webadapter.image -}}
{{- $ref := $image.repository | default "" -}}
{{- if $image.tag -}}
{{- $ref = printf "%s:%s" $ref (toString $image.tag) -}}
{{- end -}}
{{- if not (contains "@" $ref) -}}
{{- $segments := splitList "/" $ref -}}
{{- $nameTag := splitList ":" (last $segments) -}}
{{- if eq (len $nameTag) 2 -}}
{{- $path := append (initial $segments) (first $nameTag) | join "/" -}}
{{- $tag := last $nameTag -}}
{{- $minVersion := include "icm-web.robots.minWebadapterVersion" . -}}
{{- if and (or (eq $path "intershophub/icm-webadapter") (hasSuffix "/intershophub/icm-webadapter" $path)) (regexMatch "^v?[0-9]+\\.[0-9]+\\.[0-9]+$" $tag) -}}
{{- if semverCompare (printf "<%s" $minVersion) $tag -}}
{{- fail (printf "webadapter.robots.source=applicationServer requires icm-webadapter %s or newer, but the image is %s" $minVersion $ref) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
