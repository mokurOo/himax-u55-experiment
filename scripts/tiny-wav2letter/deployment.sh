# Resolve the deployment paths shared by the ASR build scripts.
deployment=${ASR_DEPLOYMENT:-tiny-wav2letter}
mlek="$root/.himax-deps/mlek-22.02"
case "$deployment" in
    tiny-wav2letter)
        model_name=tiny_wav2letter_pruned_int8
        alif=${ASR_ALIF_ROOT:-"$HOME/documents/CMSIS_examples/alif_ml-embedded-evaluation-kit"}
        model_source="$alif/resources_downloaded/tiny_asr"
        ;;
    wav2letter-pruned)
        model_name=wav2letter_pruned_int8
        model_source="$mlek/resources_downloaded/asr"
        ;;
    *)
        printf 'Unknown ASR deployment %s\n' "$deployment" >&2
        exit 2
        ;;
esac
out="$root/artifacts/$deployment"
