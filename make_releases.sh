#!/bin/bash

die() {
    echo "$*" >&2
    exit 1
}


mkdir regjohn-release
mkdir dualin12in18-release
cp ./* regjohn-release/
cp ./* dualin12in18-release/
cd regjohn-release/ || die "Unable to cd into regjohn-release"
cp pin_maps_regularjohn.py pin_maps.py
cp lower_tubes_empty.py lower_tubes.py
cp upper_tubes_in12.py upper_tubes.py
rm *.zip
zip regjohn.zip ./*

cd ../dualin12in18-release || die "Unable to cd to dualin12in18-release"
cp pin_maps_drjohn.py pin_maps.py
cp lower_tubes_in12.py lower_tubes.py
cp upper_tubes_in18.py upper_tubes.py
rm *.zip
zip dualin12in18.zip ./*
