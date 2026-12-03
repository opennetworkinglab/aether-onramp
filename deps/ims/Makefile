#### Variables ####

export ROOT_DIR ?= $(PWD)
export IMS_ROOT_DIR ?= $(ROOT_DIR)

export HOSTS_INI_FILE ?= $(IMS_ROOT_DIR)/hosts.ini

export EXTRA_VARS ?= "@$(IMS_ROOT_DIR)/vars/main.yml"

#### a. Debugging ####
ims-pingall:
	ansible-playbook -i $(HOSTS_INI_FILE) $(IMS_ROOT_DIR)/pingall.yml \
		--extra-vars "ROOT_DIR=$(ROOT_DIR)" --extra-vars $(EXTRA_VARS)

#### b. Provision the IMS ####
# Runs in the Kubernetes cluster of the SD-Core: install the core first.
ims-install:
	ansible-playbook -i $(HOSTS_INI_FILE) $(IMS_ROOT_DIR)/ims.yml --tags install \
		--extra-vars "ROOT_DIR=$(ROOT_DIR)" --extra-vars $(EXTRA_VARS)
ims-uninstall:
	ansible-playbook -i $(HOSTS_INI_FILE) $(IMS_ROOT_DIR)/ims.yml --tags uninstall \
		--extra-vars "ROOT_DIR=$(ROOT_DIR)" --extra-vars $(EXTRA_VARS)
ims-reset: ims-uninstall ims-install
