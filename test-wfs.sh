#!/usr/bin/env bash
set -euo pipefail
WFS="https://gis.floods.ypeka.gr/geoserver/floods_rev1/wfs"
LAYER="floods_rev1:el06_friv_0100_rev1"

echo "== 1. How many features? =="
curl -s "$WFS?service=WFS&version=2.0.0&request=GetFeature&typeNames=$LAYER&resultType=hits" \
  | grep -oP 'numberMatched="\K[^"]+'

echo "== 2. Which fields does it have? =="
curl -s "$WFS?service=WFS&version=2.0.0&request=DescribeFeatureType&typeNames=$LAYER" \
  | grep -oP '<xsd:element[^>]*name="\K[^"]+' | grep -v "^${LAYER#*:}$"

echo "== 3. First 2 features as GeoJSON (WGS84) =="
curl -s "$WFS?service=WFS&version=2.0.0&request=GetFeature&typeNames=$LAYER&count=2&outputFormat=application/json&srsName=EPSG:4326" \
  -o data/sample.geojson
jq '{type: .features[0].geometry.type,
     properties: .features[0].properties,
     first_point: (.features[0].geometry.coordinates | flatten | .[0:2])}' data/sample.geojson

echo "== 4. Spatial test: zones in a box over Athens–Piraeus =="
curl -s "$WFS?service=WFS&version=2.0.0&request=GetFeature&typeNames=$LAYER&resultType=hits&bbox=37.90,23.60,38.10,23.85,urn:ogc:def:crs:EPSG::4326" \
  | grep -oP 'numberMatched="\K[^"]+'
