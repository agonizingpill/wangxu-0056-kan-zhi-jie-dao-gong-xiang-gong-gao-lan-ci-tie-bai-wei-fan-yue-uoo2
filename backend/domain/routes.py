"""Mount notice window, flip history and physical rail operations."""

from fastapi import APIRouter

from domain import board_routes, borrow_routes, grant_routes, placement_routes

router = APIRouter()
router.include_router(board_routes.router)
router.include_router(grant_routes.router)
router.include_router(borrow_routes.router)
router.include_router(placement_routes.router)
