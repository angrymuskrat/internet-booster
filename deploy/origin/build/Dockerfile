FROM ghcr.io/hiddify/hiddify-manager@sha256:399c248e20d139a7dab9cf05566751bcbbce30b3a03ae832525e95dfb78333c9
# The stock installer always enrolls a WARP device, even for direct routing.
RUN cd /opt/hiddify-manager && grep -q 'add_task "Warp" install_run services/warp 1' scripts/install.sh \
    && sed -i '/add_task "Warp" install_run services\/warp 1/d' scripts/install.sh
COPY patch-lock.py test-v14-install-lock.py /tmp/lock-fix/
RUN /opt/hiddify-manager/.venv313/bin/python /tmp/lock-fix/patch-lock.py \
    && /opt/hiddify-manager/.venv313/bin/python /tmp/lock-fix/test-v14-install-lock.py /opt/hiddify-manager/scripts/common/utils.sh \
    && rm /tmp/lock-fix/patch-lock.py /tmp/lock-fix/test-v14-install-lock.py \
    && rmdir /tmp/lock-fix
