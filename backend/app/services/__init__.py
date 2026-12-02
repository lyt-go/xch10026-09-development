"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.project_register import ProjectRegisterService
from app.services.borehole_record import BoreholeRecordService
from app.services.stratum_layer import StratumLayerService
from app.services.soil_sample import SoilSampleService
from app.services.lab_test import LabTestService
from app.services.in_situ_test import InSituTestService
from app.services.rock_sample import RockSampleService
from app.services.groundwater_obs import GroundwaterObsService
from app.services.drilling_log import DrillingLogService
from app.services.survey_point import SurveyPointService
from app.services.profile_section import ProfileSectionService
from app.services.bearing_capacity import BearingCapacityService
from app.services.seismic_survey import SeismicSurveyService
from app.services.parameter_stat import ParameterStatService
from app.services.survey_report import SurveyReportService
from app.services.quality_check import QualityCheckService
from app.services.equipment_calib import EquipmentCalibService
from app.services.data_archive import DataArchiveService
from app.services.archive_loan import (
    ArchiveLoanService,
    ArchiveBackupService,
    ArchiveSendService,
    ArchiveConfirmationService,
    ExternalInspectionService,
)

loan_service = ArchiveLoanService()
backup_service = ArchiveBackupService()
send_service = ArchiveSendService()
confirmation_service = ArchiveConfirmationService()
inspection_service = ExternalInspectionService()

SERVICES: dict[str, BaseModuleService] = {
    "project_register": ProjectRegisterService(),
    "borehole_record": BoreholeRecordService(),
    "stratum_layer": StratumLayerService(),
    "soil_sample": SoilSampleService(),
    "lab_test": LabTestService(),
    "in_situ_test": InSituTestService(),
    "rock_sample": RockSampleService(),
    "groundwater_obs": GroundwaterObsService(),
    "drilling_log": DrillingLogService(),
    "survey_point": SurveyPointService(),
    "profile_section": ProfileSectionService(),
    "bearing_capacity": BearingCapacityService(),
    "seismic_survey": SeismicSurveyService(),
    "parameter_stat": ParameterStatService(),
    "survey_report": SurveyReportService(),
    "quality_check": QualityCheckService(),
    "equipment_calib": EquipmentCalibService(),
    "data_archive": DataArchiveService(),
    # 归档借阅全流程：借阅单 / 备份回执 / 外检发送 / 接入确认 / 外检任务
    "archive_loan": loan_service,
    "archive_backup": backup_service,
    "archive_send": send_service,
    "archive_confirmation": confirmation_service,
    "external_inspection": inspection_service,
    # 常见命名别名，统一分派到同一归档借阅单领域服务
    "archive": loan_service,
    "archive_borrow": loan_service,
    "archive_borrow_order": loan_service,
    "loan_order": loan_service,
    "archive_lending": loan_service,
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
